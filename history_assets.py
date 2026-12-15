"""Compare default appearance metadata for one Hoboleaks build pair.

Only manifests, static data and BLACK metadata are fetched. Icon, geometry
and texture keys and byte counts come from the respective resource indices.
"""
from __future__ import annotations

from collections import OrderedDict
from contextlib import closing
import hashlib
import http.client
import io
import json
import os
from pathlib import Path
import re
import socket
import tempfile
import time
from typing import NamedTuple
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
import urllib.request
import zlib


_BIN = 'https://binaries.eveonline.com/'
_RES = 'https://resources.eveonline.com/'
_MIB = 1024 * 1024
_MANIFEST_LIMIT = 2 * _MIB
_INDEX_LIMIT = 48 * _MIB
_STATIC_LIMIT = 64 * _MIB
_BLACK_LIMIT = 2 * _MIB
_KEY = re.compile(r'[0-9a-f]{2}/[0-9a-f]{16}_[0-9a-f]{32}')
_MANIFEST_NAME = re.compile(r'eveonline_[1-9][0-9]{0,9}\.txt')
_STATIC = re.compile(r'[a-z0-9_]+\.(?:static|fsdbinary|schema)')
_UNSAFE = re.compile(r'[\x00-\x1f\x7f\\:?#%]|(?:^|/)\.{0,2}(?:/|$)')


class _Entry(NamedTuple):
    key: str
    size: int

    @property
    def digest(self):
        return self.key[-32:]


def _path(name, prefix='res:/'):
    path = name.lower()
    if (len(path) > 1024 or not path.startswith(prefix)
            or _UNSAFE.search(path[len(prefix):])):
        raise ValueError(f'Invalid {prefix} path: {name[:120]!r}')
    return path


def _index(data, prefix='res:/'):
    rows = {}
    ambiguous = set()
    for i, line in enumerate(io.BytesIO(data)):
        if i >= 300_000:
            raise ValueError(f'Too many {prefix} index rows')
        if len(line) > 4096:
            continue
        # Work from the right: names can contain commas, and app rows
        # normally carry an extra file mode after the packed byte count.
        try:
            raw = line.rstrip(b'\r\n').decode().removeprefix('\ufeff')
            name, key, digest, size, packed = raw.rsplit(',', 4)
            if not _KEY.fullmatch(key):
                name, key, digest, size, packed, mode = raw.rsplit(',', 5)
                if not mode.isdecimal() or not _KEY.fullmatch(key):
                    continue
            name = _path(name, prefix)
            if (key[-32:] != digest or not size.isdecimal()
                    or not packed.isdecimal() or name in ambiguous):
                continue
            row = _Entry(key, int(size))
        except ValueError:
            continue
        if name in rows and rows[name] != row:
            # Never choose between conflicting keys, even if one occurs twice.
            del rows[name]
            ambiguous.add(name)
        else:
            rows[name] = row
    if not rows:
        raise ValueError(f'Empty {prefix} index')
    return rows


class FleetInterrupted(RuntimeError):
    """The current batch lacks reliable inputs. Resume from the last checkpoint."""


class ProtectedBinaryIndex(FleetInterrupted):
    """CCP explicitly denied access to this build's binary index."""

    message = 'This Binary Index is protected.'

    def __init__(self, build=None):
        self.build = build
        super().__init__(self.message if build is None else f'Build {build}: {self.message}')


def _check_protection(data):
    if data.rstrip(b'\r\n') == ProtectedBinaryIndex.message.encode('ascii'):
        raise ProtectedBinaryIndex()


def _manifest(data):
    _check_protection(data)
    row = _index(data, 'app:/').get('app:/resfileindex.txt')
    if not row or not 0 < row.size <= _INDEX_LIMIT:
        raise ValueError('Missing or oversized app:/resfileindex.txt')
    return row


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def _target(url, base):
    path = url.removeprefix(base)
    if (base not in (_BIN, _RES) or path == url or
            not (_KEY.fullmatch(path) or base == _BIN and _MANIFEST_NAME.fullmatch(path))):
        raise ValueError('Invalid official asset URL')
    return '/' + path


class _ResourceConnection:
    """One serial HTTPS connection per official host per fleet pair."""

    def __init__(self, base=_RES):
        self.base = base
        self.conn = None
        self.host = urlsplit(base).hostname
        self.proxy = urllib.request.getproxies().get('https')
        if self.proxy and urllib.request.proxy_bypass(self.host):
            self.proxy = None

    def close(self):
        if self.conn:
            self.conn.close()
            self.conn = None

    def read(self, url, limit):
        target = _target(url, self.base)
        if self.proxy:
            proxy = urlsplit(self.proxy)
            if proxy.scheme != 'http' or proxy.username is not None or not proxy.hostname:
                return _read_url(url, limit)
        if self.conn is None:
            if self.proxy:
                self.conn = http.client.HTTPSConnection(proxy.hostname, proxy.port or 80, timeout=25)
                self.conn.set_tunnel(self.host, 443)
            else:
                self.conn = http.client.HTTPSConnection(self.host, timeout=25)
        try:
            self.conn.request('GET', target)
            with self.conn.getresponse() as response:
                if response.status != 200:
                    raise HTTPError(url, response.status, response.reason, response.headers, None)
                data = response.read(limit + 1)
                if len(data) <= limit and getattr(response, 'length', None):
                    raise http.client.IncompleteRead(data, response.length)
                if len(data) > limit or response.will_close:
                    self.close()
                return data
        except Exception:
            self.close()
            raise


def _read_url(url, limit):
    with urllib.request.build_opener(_NoRedirect).open(url, timeout=25) as response:
        if response.status != 200:
            raise ValueError(f'Unexpected HTTP status {response.status}')
        data = response.read(limit + 1)
        if len(data) <= limit and getattr(response, 'length', None):
            raise http.client.IncompleteRead(data, response.length)
        return data


def _transient(exc):
    if isinstance(exc, HTTPError):
        return exc.code in (408, 500, 502, 503, 504) and not (exc.headers or {}).get('Retry-After')
    if isinstance(exc, URLError):
        exc = exc.reason
    return (isinstance(exc, (TimeoutError, ConnectionResetError, ConnectionAbortedError,
                             BrokenPipeError, http.client.IncompleteRead))
            or isinstance(exc, socket.gaierror) and exc.errno == socket.EAI_AGAIN)


def _download(url, limit, connection=None):
    # The CDN serves both raw bytes and gzip streams. Bound both independently.
    wire_limit = limit + 65536
    _target(url, _BIN if url.startswith(_BIN) else _RES)
    read = connection.read if connection else _read_url
    for attempt in range(3):
        try:
            data = read(url, wire_limit)
            break
        except (OSError, http.client.HTTPException) as exc:
            if isinstance(exc, HTTPError):
                exc.close()
            if attempt == 2 or not _transient(exc):
                raise
            time.sleep(0.5 * 2**attempt)
    if len(data) > wire_limit:
        raise ValueError('Download exceeds size limit')
    if data.startswith(b'\x1f\x8b'):
        decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
        data = decoder.decompress(data, limit + 1)
        if not decoder.eof or decoder.unused_data:
            raise ValueError('Invalid or oversized gzip stream')
    if len(data) > limit:
        raise ValueError('Unpacked size limit exceeded')
    # CCP may return a successful HTTP status with a denial as the body.
    # Check after decoding, outside the transport retry loop.
    if url.startswith(_BIN) and _MANIFEST_NAME.fullmatch(url[len(_BIN):]):
        _check_protection(data)
    return data


def _save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    name = Path(tmp.name)
    try:
        with tmp:
            tmp.write(data)
        os.replace(name, path)
    finally:
        name.unlink(missing_ok=True)


def _md5(data):
    return hashlib.md5(data, usedforsecurity=False).hexdigest()


def _read_checked(path, size, digest):
    with path.open('rb') as f:
        data = f.read(size + 1)
    if len(data) != size or _md5(data) != digest:
        raise ValueError(f'Cached size or MD5 mismatch: {digest}')
    return data


class _Cache:
    """Only build manifests need a URL lookup. All other keys embed the MD5."""

    def __init__(self, root, offline, strict=False):
        self.root = Path(root)
        self.offline = offline
        self.strict = strict
        self.pause = None
        self.protected = set()
        self.parsed = {}
        self.tables = {}
        self.failures = {}
        self.black = OrderedDict()
        self.black_bytes = 0
        self.last_index = None
        self.connection = None
        self.binary = None

    def download(self, base, name, limit):
        if self.offline or self.pause:
            raise FleetInterrupted(self.pause or 'Offline')
        connection = self.connection if base == _RES else self.binary
        try:
            if connection:
                return _download(base + name, limit, connection)
            return _download(base + name, limit)
        except (OSError, http.client.HTTPException, ValueError, zlib.error) as exc:
            # Parsers can turn I/O exceptions into warnings. Keep a separate
            # stop signal so a failed transfer cannot poison an entire batch.
            code = getattr(exc, 'code', None)
            if code in (401, 403, 429) or (self.strict and code not in (404, 410)):
                self.pause = _error(exc)
            raise

    def _blob(self, digest):
        return self.root / 'md5' / digest[:2] / digest

    def manifest(self, build):
        if type(build) is not int or not 0 < build <= 2**32 - 1:
            raise ValueError('Invalid build number')
        if build not in self.protected:
            try:
                return self._manifest_for_build(build)
            except ProtectedBinaryIndex:
                self.protected.add(build)
        raise ProtectedBinaryIndex(build)

    def _manifest_for_build(self, build):
        url = f'{_BIN}eveonline_{build}.txt'
        pointer = self.root / 'urls' / f'eveonline_{build}.json'
        try:
            with pointer.open('rb') as f:
                ref = json.loads(f.read(1024))
            digest, size = ref['md5'], ref['size']
            if (ref['url'] != url or not re.fullmatch('[0-9a-f]{32}', digest)
                    or type(size) is not int or not 0 < size <= _MANIFEST_LIMIT):
                raise ValueError('Invalid manifest cache entry')
            return _manifest(_read_checked(self._blob(digest), size, digest))
        except (OSError, ValueError, TypeError, KeyError) as exc:
            if self.offline:
                raise FileNotFoundError(f'Offline manifest missing or invalid: {build}') from exc
        data = self.download(_BIN, url[len(_BIN):], _MANIFEST_LIMIT)
        row = _manifest(data)
        digest = _md5(data)
        _save(self._blob(digest), data)
        ref = dict(url=url, md5=digest, size=len(data))
        _save(pointer, json.dumps(ref).encode())
        return row

    def fetch(self, base, row, limit, parse=None):
        if not 0 < row.size <= limit:
            raise ValueError(f'Invalid or excessive size: {row.size}')
        key = row.digest, row.size
        if key in self.failures:
            message, code = self.failures[key]
            if code:
                raise HTTPError(base + row.key, code, message, {}, None)
            raise OSError(message)
        if parse is _index and self.last_index and self.last_index[0] == key:
            return self.last_index[1]
        black = limit == _BLACK_LIMIT and parse is None
        if black and key in self.black:
            self.black.move_to_end(key)
            return self.black[key]
        try:
            result = self._fetch(base, row, parse)
        except Exception as exc:
            # Store text only. Tracebacks would retain the build and raw blobs.
            self.failures[key] = (str(exc.reason)[:240], exc.code) if isinstance(exc, HTTPError) else (_error(exc), None)
            raise
        if parse is _index:
            self.last_index = key, result
        elif black:
            self.black[key] = result
            self.black_bytes += len(result)
            while self.black_bytes > 16 * _MIB or len(self.black) > 512:
                self.black_bytes -= len(self.black.popitem(last=False)[1])
        return result

    def _fetch(self, base, row, parse):
        path = self._blob(row.digest)
        try:
            data = _read_checked(path, row.size, row.digest)
        except (OSError, ValueError) as exc:
            if self.offline:
                if isinstance(exc, ValueError):
                    raise
                raise FileNotFoundError(f'Offline resource missing or invalid: {row.key}') from exc
        else:
            return parse(data) if parse else data
        data = self.download(base, row.key, row.size)
        if len(data) != row.size or _md5(data) != row.digest:
            raise ValueError(f'Unpacked size or MD5 mismatch: {row.key}')
        result = parse(data) if parse else data
        try:
            _save(path, data)
        except OSError as exc:
            if self.strict:
                self.pause = _error(exc)
            raise
        return result


class _Build:
    def __init__(self, number, cache):
        self.cache = cache
        self.rows = cache.fetch(_BIN, cache.manifest(number), _INDEX_LIMIT, _index)
        self.sof = {}
        self.blocked = False

    def _read(self, path, limit):
        if self.blocked:
            raise PermissionError('HTTP 403: build access stopped')
        row = self.rows.get(path)
        if row is None:
            raise FileNotFoundError(path)
        try:
            return self.cache.fetch(_RES, row, limit)
        except HTTPError as exc:
            if exc.code == 403:
                self.blocked = True
            raise

    def read_app(self, filename):
        if not _STATIC.fullmatch(filename):
            raise ValueError('Expected a lowercase static data basename')
        path = 'res:/staticdata/' + filename
        if path not in self.rows:
            raise FileNotFoundError(path)
        try:
            return self._read(path, _STATIC_LIMIT)
        except FileNotFoundError as exc:
            # HistoricalGraphics tries an older format on FileNotFoundError.
            # A missing cached blob does not mean this build lacks the table.
            raise OSError(f'Indexed static data unavailable: {path}') from exc

    def read_resource(self, name):
        path = _path(name)
        if not path.endswith('.black'):
            raise ValueError('Only BLACK metadata may be downloaded')
        return self._read(path, _BLACK_LIMIT)

    def collect(self, dna):
        # Reuse a traversal across builds only if every BLACK input
        # is still present and identical. Rejoin asset keys to each build below.
        key = json.dumps(dna, sort_keys=True)
        if key in self.sof:
            return self.sof[key]
        if key in self.cache.parsed:
            inputs, result = self.cache.parsed[key]
            if all(self.rows.get(path) == row for path, row in inputs.items()):
                self.sof[key] = result
                return result

        inputs = {}
        failures = []

        def read(path):
            try:
                data = self.read_resource(path)
            except Exception as exc:
                failures.append(f'{path}: {_error(exc)}')
                raise
            inputs[path.lower()] = self.rows[path.lower()]
            return data

        try:
            from sof_black import collect_sof
            result = collect_sof(dna, read)
            if inputs and not failures:
                self.cache.parsed[key] = inputs, result
        except Exception as exc:
            result = dict(assets={}, complete=False, warnings=[_error(exc)])
        if failures:
            result = dict(result, complete=False, warnings=result['warnings'] + failures)
        self.sof[key] = result
        return result


def _error(exc):
    return f'{type(exc).__name__}: {str(exc)[:240]}'


def _load(build, cache):
    client = None
    try:
        client = _Build(build, cache)
        from historical_dna import HistoricalGraphics
        return client, HistoricalGraphics(client.read_app, shared_tables=cache.tables), None
    except ProtectedBinaryIndex:
        raise
    except Exception as exc:
        return client, None, _error(exc)


def _empty(number, fleet=False):
    data = dict(build=number, graphicID=None, iconID=None, icon=None,
                iconPath=None, iconBytes=None, dna=None, materialSetID=None, verified=False)
    if fleet:
        data['present'] = None
    return data


class _Side:
    """Keep the indexed icon and the evidence linking it to a type separate."""

    def __init__(self, number, loaded, type_id, hint, key, fleet):
        self.data = _empty(number, fleet)
        self.client, graphics, failure = loaded
        self.warnings = [failure] if failure else []
        self.assets = {}
        self.complete = False
        record = {}
        if graphics is not None:
            try:
                record = graphics.resolve(type_id)
            except Exception as exc:
                self.warnings.append(_error(exc))
        self.warnings.extend(record.get('warnings', []))
        linked = record.get('graphicID') is not None or record.get('iconID') is not None
        if fleet:
            self.data['present'] = record.get('present')
            # SDE defines membership only. Even icon hints can refer to another build.
            hint = {}
        elif not linked and graphics is not None and hint.get('graphicID') and self.warnings:
            try:
                record = graphics.resolve_graphic(hint['graphicID'])
                self.warnings.extend(record.get('warnings', []))
                self.warnings.append('Unverified type association: using a candidate graphic ID.')
            except Exception as exc:
                self.warnings.append(_error(exc))

        self.data['graphicID'] = record.get('graphicID')
        self.data['iconID'] = record.get('iconID')
        self.dna = record.get('dna')
        if self.dna:
            self.data['materialSetID'] = self.dna.get('materialSetID')
            self.data['dna'] = ':'.join(self.dna[k] for k in ('hull', 'faction', 'race'))
        self.evidence = bool(self.dna or record.get('iconPath'))
        if fleet and not record.get('iconPath'):
            self.path = None
            return
        self._icon(record.get('iconPath'), linked, (hint.get('path') or '').lower(), hint.get(key))

    def _icon(self, actual, linked, candidate_path, patch_key):
        if candidate_path.endswith('_64_bp.png') and not (actual or '').lower().endswith('_64_bp.png'):
            # A graphic folder alone cannot establish the blueprint variant.
            actual = None
            self.warnings.append('Blueprint icon variant unverified. Using the patch hint.')
        self.path = None
        if actual or candidate_path:
            try:
                self.path = _path(actual or candidate_path)
            except ValueError as exc:
                self.warnings.append(str(exc))
        row = self.client.rows.get(self.path) if self.client else None
        if actual or row:
            self.data['iconPath'] = self.path
        if row:
            self.data['icon'] = row.key
            self.data['iconBytes'] = row.size
            self.data['verified'] = bool(linked and actual)
        elif self.path:
            self.warnings.append(f'Icon missing from resource index: {self.path}')
        if not self.data['verified']:
            # Do not attach a key for a different path to a known historical icon.
            if not row and patch_key and _KEY.fullmatch(patch_key):
                if not actual or self.path == candidate_path:
                    self.data['icon'] = patch_key
                    self.warnings.append('Using an unverified patch icon key.')
            self.warnings.append('Unverified icon: historical type or icon lookup incomplete.')

    def collect(self):
        if not self.dna:
            self.warnings.append('Default DNA unavailable.')
            return
        result = self.client.collect(self.dna)
        self.warnings.extend(result['warnings'])
        self.complete = result['complete']
        if not self.complete and not result['warnings']:
            self.warnings.append('Incomplete BLACK metadata.')
        for name, source in result['assets'].items():
            try:
                path = _path(name)
            except ValueError as exc:
                self.warnings.append(str(exc))
                self.complete = False
                continue
            row = self.client.rows.get(path)
            if row is None:
                self.warnings.append(f'Asset missing from resource index: {path}')
                self.complete = False
            self.assets[path] = row, source


def _files(left, right):
    files = []
    for path in sorted(left.assets.keys() | right.assets.keys()):
        old, old_source = left.assets.get(path, (None, None))
        new, new_source = right.assets.get(path, (None, None))
        files.append([path, old and old.key, new and new.key,
                      old and old.size, new and new.size, new_source or old_source])
    return files


def _fleet_status(left, right):
    sides = (left, right)
    for side in sides:
        if side.dna:
            side.collect()
    known = [side for side in sides if side.data['present'] is True]
    if not known:
        return ('not_applicable' if all(s.data['present'] is False for s in sides)
                else 'unavailable')
    if any(s.data['present'] is None for s in sides) or any(s.warnings for s in known):
        return 'partial'
    if not any(s.dna for s in known):
        return 'not_applicable'
    for side in known:
        if not side.dna:
            side.warnings.append('Default DNA unavailable.')
    # Only a confirmed absent type has a known empty dependency set.
    return 'ok' if all(s.complete for s in known) else 'partial'


def _compare(left, right, fleet):
    verified = left.data['verified'] and right.data['verified']
    old, new = left.data['icon'], right.data['icon']
    paths_changed = left.data['iconPath'] and right.data['iconPath'] and left.path != right.path
    changed = paths_changed or (old and new and old != new)
    warnings = []
    if fleet:
        status = _fleet_status(left, right)
        if status == 'not_applicable':
            warnings.append('Neither build has a default SOF appearance for this type.')
        if paths_changed:
            warnings.append(f'Icon path changed from {left.path} to {right.path}.')
    elif not left.evidence and not right.evidence:
        status = 'unavailable'
        warnings.append('No historical graphic or icon mapping in either build.')
    elif verified and not changed:
        status = 'not_applicable'
        warnings.append('Historical icon path and key are unchanged.')
    elif verified and not (left.dna or right.dna or left.warnings or right.warnings):
        status = 'not_applicable'
        warnings.append('Neither type has a default SOF appearance.')
    elif not changed:
        status = 'partial'
        warnings.append('Icon change could not be established. Skipped BLACK comparison.')
    else:
        left.collect()
        right.collect()
        complete = left.complete and right.complete and not (left.warnings or right.warnings)
        status = 'ok' if verified and complete else 'partial'
        if paths_changed:
            warnings.append(f'Icon path changed from {left.path} to {right.path}.')
    files = _files(left, right)
    if status == 'partial' and any(not a or not b for _, a, b, *_ in files):
        warnings.append('Missing file keys are unconfirmed, not evidence of addition or removal.')
    for side in (left, right):
        if side.client and side.client.blocked:
            side.warnings.append('HTTP 403: stopped accessing this build.')
        warnings.extend(f"Build {side.data['build']}: {w}" for w in side.warnings)
    return dict(status=status, before=left.data, after=right.data, files=files,
                warnings=list(dict.fromkeys(warnings)))


def collect_pair(before: int, after: int, candidates: dict[int, dict], cache: Path,
                 *, offline=False, fleet=False) -> dict[int, dict]:
    """Return one report per candidate for this exact patch's build pair.

    verified means the type's historical icon path was resolved and indexed.
    Only an ok report establishes additions/removals from one-sided file keys.
    partial has incomplete evidence, unavailable lacks both historical mappings,
    and not_applicable indicates a verified non-trigger or no default appearance.
    """
    with closing(_batches(before, after, candidates, cache, offline, fleet, len(candidates))) as batches:
        return next(batches, {})


def iter_fleet(before, after, candidates, cache, *, offline=False, batch_size=16):
    """Yield ordered report dictionaries. Pass only outstanding TypeIDs on resume.

    Each invocation owns one pair of builds. Candidate values are ignored.
    present is False only for a missing key in a successfully read type table.
    FleetInterrupted leaves the current batch unreported for a later resume.
    """
    if type(batch_size) is not int or batch_size <= 0:
        raise ValueError('batch_size must be a positive integer')
    yield from _batches(before, after, candidates, cache, offline, True, batch_size, strict=True)


def _batches(before, after, candidates, cache, offline, fleet, batch_size, strict=False):
    if not candidates:
        return
    store = _Cache(cache, offline, strict)
    if fleet and not offline:
        with (closing(_ResourceConnection()) as store.connection,
              closing(_ResourceConnection(_BIN)) as store.binary):
            yield from _reports(before, after, candidates, store, fleet, batch_size)
    else:
        yield from _reports(before, after, candidates, store, fleet, batch_size)


def _check_build(number, loaded, store):
    if not store.strict:
        return
    _, graphics, failure = loaded
    if store.pause or failure:
        raise FleetInterrupted(f'Build {number}: {store.pause or failure}')
    # HistoricalGraphics lazily caches (lookup, info) for each requested
    # table. A missing individual ID still has a working lookup.
    for kind, (lookup, info) in getattr(graphics, '_tables', {}).items():
        if lookup is None:
            raise FleetInterrupted(f'Build {number}, {kind}: {info}')


def _reports(before, after, candidates, store, fleet, batch_size):
    clients = {}
    for n in dict.fromkeys((before, after)):
        clients[n] = _load(n, store)
        _check_build(n, clients[n], store)
    reports = {}
    for tid, hint in candidates.items():
        try:
            left = _Side(before, clients[before], int(tid), hint, 'old', fleet)
            _check_build(before, clients[before], store)
            right = _Side(after, clients[after], int(tid), hint, 'new', fleet)
            _check_build(after, clients[after], store)
            reports[tid] = _compare(left, right, fleet)
        except FleetInterrupted:
            raise
        except Exception as exc:
            reports[tid] = dict(status='unavailable', before=_empty(before, fleet), after=_empty(after, fleet),
                                files=[], warnings=[_error(exc)])
        if store.strict and store.pause:
            raise FleetInterrupted(f'Build pair {before}/{after}: {store.pause}')
        if fleet:
            reports[tid]['fleet'] = True
        if len(reports) == batch_size:
            yield reports
            reports = {}
    if reports:
        yield reports
