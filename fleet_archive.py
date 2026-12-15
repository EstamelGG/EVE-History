"""Reversible fleet archive for exclusive use during publication.
append() stages one chronological sample at a time. Only publish() commits
it. Replay uncommitted samples from
the collector's checkpoints after interruption.

Each yearly JSON array is newest first, one record per line. Starting at
current, undo a patch, emit its report, then undo the intervening gap.
Build numbers are shared by all ships and come from the patch identity.
"""
from collections import defaultdict
from contextlib import contextmanager
import gzip
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory, TemporaryFile
from weakref import finalize


MANIFEST = 'manifest.json'
CURRENT = 'current/ships.json.gz'


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False,
                      separators=(',', ':')).encode()


def _digest(value):
    return sha256(_json(value)).hexdigest()


def _checksum(path):
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


def _patch(p):
    _require(isinstance(p, list) and len(p) == 4 and isinstance(p[0], str)
             and re.match(r'[0-9]{4}(?:-|$)', p[0]) and type(p[1]) is int
             and type(p[2]) is int and isinstance(p[3], str) and p[3], 'Invalid patch identity')
    return p.copy()


def _history(p):
    return f'history/{p[0][:4]}.json.gz'


def _split(patch, reports):
    before, after, metadata = {}, {}, {}
    for tid, report in reports.items():
        _require(type(tid) is int and tid > 0, 'Expected positive integer type ID')
        key = str(tid)
        meta = report.copy()
        left, right = meta.pop('before').copy(), meta.pop('after').copy()
        _require(left.pop('build') == patch[1] and right.pop('build') == patch[2],
                 f'Build mismatch for {tid}')
        old, new = {}, {}
        paths = []
        for path, a, b, size_a, size_b, source in meta.pop('files'):
            _require(isinstance(path, str) and path not in old and path not in new,
                     f'Invalid or duplicate file path for {tid}')
            paths.append(path)
            if b is not None or size_b is not None:
                new[path] = [b, size_b, source]
            if a is not None or size_a is not None or path not in new:
                old[path] = [a, size_a, source]
        # The engine normally emits the sorted union. Preserve exceptions.
        metadata[key] = [meta, paths if paths != sorted(paths) else None]
        before[key], after[key] = [left, old], [right, new]
    return before, after, metadata


def _restore(patch, before, after, metadata):
    _require(before.keys() == after.keys() == metadata.keys(), 'Roster mismatch')
    reports = {}
    for key, (meta, order) in metadata.items():
        left, old = before[key]
        right, new = after[key]
        files = []
        for path in order if order is not None else sorted(old.keys() | new.keys()):
            a, size_a, source = old.get(path, (None, None, None))
            b, size_b, source = new.get(path, (None, None, source))
            files.append([path, a, b, size_a, size_b, source])
        reports[int(key)] = dict(meta, before=dict(left, build=patch[1]),
                                 after=dict(right, build=patch[2]), files=files)
    return reports


def _delta(older, newer):
    """None deletes a ship or file. An absent change leaves it untouched."""
    changes = dict.fromkeys(newer.keys() - older.keys())
    for key, (side, files) in older.items():
        if key not in newer:
            changes[key] = [side, files]
            continue
        other, current = newer[key]
        edits = dict.fromkeys(current.keys() - files.keys())
        edits.update((path, value) for path, value in files.items() if current.get(path) != value)
        same = _json(side) == _json(other)
        if edits or not same:
            changes[key] = [None if same else side, edits]
    return changes


def _undo(newer, changes):
    older = newer.copy()
    for key, change in changes.items():
        if change is None:
            del older[key]
            continue
        side, edits = change
        current, files = newer.get(key, (None, {}))
        previous = files.copy()
        for path, value in edits.items():
            if value is None:
                del previous[path]
            else:
                previous[path] = value
        older[key] = [current if side is None else side, previous]
    return older


@contextmanager
def _compressed(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('wb') as raw:
        with gzip.GzipFile(filename='', fileobj=raw, mode='wb', mtime=0, compresslevel=6) as stream:
            yield stream


def _records(path):
    with gzip.open(path, 'rb') as stream:
        _require(stream.readline() == b'[\n', 'Invalid history header')
        first = True
        for line in stream:
            if line == b']\n':
                _require(not stream.read(1), 'Trailing history data')
                return
            _require(first or line.startswith(b','), 'Invalid history separator')
            yield line if first else line[1:]
            first = False
        raise ValueError('Truncated history')


def _recover(root):
    """A pending journal means publication stopped before the commit point."""
    journal = root / '.fleet-rollback'
    if not journal.exists():
        return
    names = json.loads((journal / 'paths.json').read_bytes())
    for name in names:
        _require(name in (MANIFEST, CURRENT) or re.fullmatch(r'history/[0-9]{4}\.json\.gz', name),
                 'Invalid rollback path')
        backup = journal / name
        if backup.exists():
            shutil.copyfile(backup, journal / 'restore')
            os.replace(journal / 'restore', root / name)
        else:
            (root / name).unlink(missing_ok=True)
    with TemporaryDirectory(dir=root, prefix='.fleet-stage-') as tmp:
        journal.rename(Path(tmp) / 'done')


class FleetArchive:
    def __init__(self, root='data'):
        self.root = Path(root)
        _recover(self.root)
        # A killed process can leave its TemporaryDirectory behind before or
        # after the journal rename. Only reclaim marked staging directories.
        for stage in self.root.glob('.fleet-stage-*'):
            marker = stage / '.fleet-owner'
            if marker.is_file() and marker.read_bytes() == stage.name.encode():
                shutil.rmtree(stage)
        self._pending = defaultdict(list)
        self._spool = self._latest = None
        self._ids = []
        self._files = {}
        self.watermark = None
        manifest = self.root / MANIFEST
        if not manifest.exists():
            _require(not (self.root / CURRENT).exists() and
                     not any((self.root / 'history').glob('*.json.gz')), 'Missing manifest')
            self._revision = None
            return
        raw = manifest.read_bytes()
        self._revision = sha256(raw).digest()
        data = json.loads(raw)
        checksum = data.pop('sha256')
        _require(data['version'] == 1 and checksum == _digest(data), 'Invalid archive manifest')
        self._ids = [_patch(p) for p in data['patches']]
        self.watermark = _patch(data['watermark']) if data['watermark'] is not None else None
        _require(all(a < b for a, b in zip(self._ids, self._ids[1:])) and
                 (not self._ids or self.watermark and self.watermark >= self._ids[-1]),
                 'Invalid archive timeline')
        self._files = data['files']
        _require(set(self._files) == {CURRENT, *map(_history, self._ids)}, 'Missing archive entries')

    def completed_ids(self):
        return [p.copy() for p in self._ids]

    def _check_revision(self):
        path = self.root / MANIFEST
        actual = sha256(path.read_bytes()).digest() if path.is_file() else None
        _require(actual == self._revision, 'Archive manifest changed. Reopen the archive.')
        years = {p.relative_to(self.root).as_posix()
                 for p in (self.root / 'history').glob('*.json.gz')}
        _require(years == self._files.keys() - {CURRENT}, 'Unexpected or missing history files')

    def _checked(self, name):
        path = self.root / name
        _require(_checksum(path) == self._files[name], f'Checksum mismatch: {name}')
        return path

    def _current(self):
        if self._latest is not None:
            return self._latest
        if not self._files:
            return {}
        with gzip.open(self._checked(CURRENT), 'rb') as stream:
            snapshot = json.load(stream)
        _require(snapshot['patch'] == (self._ids[-1] if self._ids else None), 'Wrong current patch')
        return snapshot['ships']

    def append(self, patch, reports):
        patch = _patch(patch)
        _require(not self._ids or patch > self._ids[-1], 'Duplicate or out-of-order patch')
        _require(self.watermark is None or patch > self.watermark, 'Patch already covered by watermark')
        before, after, meta = _split(patch, reports)
        record = dict(patch=patch, metadata=meta, undo=_delta(before, after),
                      gap=_delta(self._current(), before) if self._ids else {},
                      sha256=_digest(reports))
        # Detach from mutable caller data. Only the newest snapshot stays in memory.
        latest = json.loads(_json(after))
        payload = gzip.compress(_json(record), compresslevel=1, mtime=0)
        if self._spool is None:
            self._spool = TemporaryFile()
            self._close = finalize(self, self._spool.close)
        offset = self._spool.seek(0, os.SEEK_END)
        self._spool.write(payload)
        self._pending[_history(patch)].append((offset, len(payload)))
        self._latest = latest
        self._ids.append(patch)

    def _lines(self, name):
        for offset, length in reversed(self._pending.get(name, ())):
            self._spool.seek(offset)
            yield gzip.decompress(self._spool.read(length)) + b'\n'
        if name in self._files:
            yield from _records(self._checked(name))

    def iter_reports(self):
        yield from self._replay(detach=True)

    def _replay(self, *, detach):
        self._check_revision()
        after = self._current()
        index = len(self._ids)
        for name in sorted(set(map(_history, self._ids)), reverse=True):
            for line in self._lines(name):
                record = json.loads(line)
                index -= 1
                patch = record['patch']
                _require(index >= 0 and patch == self._ids[index] and _history(patch) == name,
                         'Missing or misplaced patch')
                before = _undo(after, record['undo'])
                reports = _restore(patch, before, after, record['metadata'])
                encoded = _json(reports)
                _require(sha256(encoded).hexdigest() == record['sha256'], f'Invalid reconstructed patch {patch}')
                after = _undo(before, record['gap'])
                # Callers may modify the yielded reports during export.
                if detach:
                    reports = {int(k): v for k, v in json.loads(encoded).items()}
                yield patch, reports
        _require(index == 0, 'Missing historical patches')

    def verify(self):
        for _ in self._replay(detach=False):
            pass

    def publish(self, expected_ids, watermark):
        expected = [_patch(p) for p in expected_ids]
        _require(expected == self._ids, 'Incomplete or out-of-order sample sequence')
        if watermark is not None:
            watermark = _patch(watermark)
        for bound in (self.watermark, self._ids[-1] if self._ids else None):
            _require(bound is None or watermark and watermark >= bound, 'Watermark regression')
        self._check_revision()
        if self._files:
            self._checked(CURRENT)
        self.root.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=self.root, prefix='.fleet-stage-') as tmp:
            (Path(tmp) / '.fleet-owner').write_bytes(Path(tmp).name.encode())
            candidate = Path(tmp) / 'candidate'
            with _compressed(candidate / CURRENT) as stream:
                stream.write(_json(dict(patch=expected[-1] if expected else None, ships=self._current())))
            for name in set(map(_history, expected)):
                target = candidate / name
                if name not in self._pending:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(self._checked(name), target)
                    continue
                with _compressed(target) as stream:
                    stream.write(b'[\n')
                    for i, line in enumerate(self._lines(name)):
                        if i:
                            stream.write(b',')
                        stream.write(line)
                    stream.write(b']\n')
            files = {name: _checksum(candidate / name) for name in {CURRENT, *map(_history, expected)}}
            data = dict(version=1, patches=expected, watermark=watermark, files=files)
            (candidate / MANIFEST).write_bytes(_json(dict(data, sha256=_digest(data))))
            FleetArchive(candidate).verify()
            self._check_revision()
            changed = sorted(self._pending) + [CURRENT, MANIFEST]
            self._install(candidate, changed)
        if self._spool is not None:
            self._close()
        self.__init__(self.root)

    def _install(self, candidate, names):
        backup = candidate.parent / 'backup'
        backup.mkdir()
        for name in names:
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                (backup / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(target, backup / name)
        (backup / 'paths.json').write_bytes(_json(names))
        journal = self.root / '.fleet-rollback'
        backup.rename(journal)
        try:
            for name in names:
                os.replace(candidate / name, self.root / name)
            journal.rename(backup)
        except BaseException:
            _recover(self.root)
            raise
