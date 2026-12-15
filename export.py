"""Package a file:// application. Only hoboleaks.py supplies historical observations."""
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from bisect import bisect_right
import gzip
import hashlib
from http.client import HTTPException
from io import BytesIO
from itertools import accumulate
import json
from pathlib import Path
import re
import shutil
import sqlite3
from urllib.error import HTTPError
from urllib.request import urlopen
from zipfile import ZipFile
import zlib

from collect_history import (check_fleet, collect, discover, historic_id, id_changes, load_fleet,
                             patch_indices, write_script)



def rows(path):
    with path.open(encoding='utf8') as stream:
        for line in stream:
            yield json.loads(line)


def readonly(path):
    return sqlite3.connect(path.resolve().as_uri() + '?mode=ro&immutable=1', uri=True)


def bilingual(zh, en):
    return [zh, en] if zh and en and zh != en else zh or en or ''


def historical_icon(cache, folder, resource, *, offline=False):
    md5 = resource.split('_')[1]
    target = cache / (md5 + '.png')
    data = target.read_bytes() if target.is_file() else None
    if not data or hashlib.md5(data).hexdigest() != md5:
        if offline:
            return None
        try:
            with urlopen('https://resources.eveonline.com/' + resource, timeout=10) as response:
                data = response.read(2**20)
            if data.startswith(b'\x1f\x8b'):
                data = gzip.decompress(data)
        except (OSError, EOFError, zlib.error):
            return None
        if not data.startswith(b'\x89PNG') or hashlib.md5(data).hexdigest() != md5:
            return None
        target.write_bytes(data)
    (folder / target.name).write_bytes(data)
    return resource


def observed_files(events, entries):
    status = [(row[0], row[4] == '已收录') for row in events if row[2] == '收录状态']
    if not status:
        return list(range(len(entries)))
    matches = []
    for position, entry in enumerate(entries):
        boundary = bisect_right(status, (entry[0], True))
        present = status[boundary-1][1] if boundary else not status[0][1]
        if present:
            matches.append(position)
    return matches


def sample_builds(patches, spans, missing):
    """Estimate coverage only for sampling. Never infer file sizes or change history."""
    # Start with the earliest file observations, then maximize distinct uncovered hashes.
    for turn in range(16):
        if not missing:
            break
        delta = [0] * (len(patches) + 1)
        for key in missing:
            end = 0
            for left, right in sorted(spans[key]):
                if right > end:
                    delta[max(left, end)] += 1
                    delta[right] -= 1
                    end = right
        counts = list(accumulate(delta))
        if not max(counts):
            break
        index = counts.index(max(counts)) if turn else next(i for i, n in enumerate(counts) if n)
        yield patches[index][2]
        missing = {k for k in missing if not any(lo <= index < hi for lo, hi in spans[k])}


def binary(name, limit):
    with urlopen('https://binaries.eveonline.com/' + name, timeout=10) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError('Oversized download')
    if data.startswith(b'\x1f\x8b'):
        with gzip.GzipFile(fileobj=BytesIO(data)) as stream:
            data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError('Oversized index')
    return data


def index_sizes(build, wanted, seen):
    manifest = binary(f'eveonline_{build}.txt', 2**20)
    if manifest.strip() == b'This Binary Index is protected.':
        return '', {}
    match = re.search(rb'^app:/resfileindex\.txt,([0-9a-f]{2}/[0-9a-f]{16}_([0-9a-f]{32})),\2,(\d+),',
                      manifest, re.M | re.I)
    if not match:
        raise ValueError('Missing resource index')
    digest = match[2].decode().lower()
    if digest in seen:
        return digest, {}
    data = binary(match[1].decode(), 32 * 2**20)
    if len(data) != int(match[3]) or hashlib.md5(data).hexdigest() != digest:
        raise ValueError('Resource index checksum mismatch')
    sizes = {}
    for line in data.splitlines():
        # CSV tail: location, MD5, original bytes, compressed bytes.
        fields = line.rsplit(b',', 4)
        if len(fields) == 5 and fields[1].endswith(b'_' + fields[2]) and fields[3].isdigit():
            key = fields[2].decode('ascii').lower()
            if key in wanted:
                sizes[key] = int(fields[3])
    return digest, sizes


def file_sizes(patches, resources, changes, icons, cache, *, offline=False):
    spans = defaultdict(list)
    for _, entries in resources:
        for j, (i, old, new, _) in enumerate(entries):
            if old and (not j or entries[j-1][2] != old):
                spans[old[-32:]].append((max(i-1, 0), i))
            end = entries[j+1][0] if j+1 < len(entries) else len(patches)
            spans[new[-32:]].append((i, end))
    for events in changes.values():
        for i, _, field, _, value, _ in events:
            if field == '收录图标' and value:
                spans[value[-32:]].append((i, i+1))
    wanted = spans.keys()
    sizes = {}
    for icon in icons.glob('*.png'):
        try:
            data = icon.read_bytes()
        except OSError:
            continue
        key = hashlib.md5(data).hexdigest()
        if key in wanted:
            sizes[key] = len(data)
    print('File sizes from local icons:', len(sizes), flush=True)
    # Keep the plan independent of cache hits so a warm run doesn't sample 16 more builds.
    builds = [] if offline else sample_builds(patches, spans, wanted - sizes.keys())
    try:
        saved = json.loads(cache.read_bytes())
        sampled = {k: v for k, v in saved['builds'].items() if isinstance(v, str)}
        for key, size in saved['sizes'].items():
            if key in wanted and type(size) is int and size >= 0:
                sizes.setdefault(key, size)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        sampled = {}
    for build_number in builds:
        if str(build_number) in sampled or len(sizes) == len(wanted):
            continue
        try:
            digest, found = index_sizes(build_number, wanted - sizes.keys(), sampled.values())
        except (OSError, EOFError, HTTPException, ValueError, zlib.error) as error:
            if isinstance(error, HTTPError) and error.code in (403, 404):
                sampled[str(build_number)] = ''
            print('Skipping resource index', build_number, error, flush=True)
            continue
        sampled[str(build_number)] = digest
        sizes.update(found)
        print('Resource index', build_number, 'added', len(found), 'sizes', flush=True)
    try:
        cache.write_text(json.dumps(dict(builds=sampled, sizes=sizes), separators=(',', ':')))
    except OSError as error:
        print('Cannot cache file sizes:', error)
    print('File sizes:', len(sizes), 'of', len(wanted))
    return sizes


def icon_sources(work, files):
    """Index possible paths, including obsolete icon folders still seen by Hoboleaks."""
    graphics = defaultdict(set)
    for row in rows(work / 'graphics.jsonl'):
        if folder := row.get('iconFolder'):
            folder = folder.lower().removeprefix('res:/').rstrip('/')
            gid = row['_key']
            for blueprint, suffix in ((False, '_64.png'), (True, '_64_bp.png')):
                path = f'{folder}/{gid}{suffix}'
                if path in files:
                    graphics[gid, blueprint].add(path)
    explicit = {}
    for row in rows(work / 'icons.jsonl'):
        path = row.get('iconFile', '').lower().removeprefix('res:/')
        if path.endswith('.png') and path in files:
            explicit[row['_key']] = path
    for path in files.keys() - set(explicit.values()):
        if match := re.search(r'/icons/(\d+)_64(_bp)?\.png$', path):
            graphics[int(match[1]), bool(match[2])].add(path)
    return graphics, explicit


def icon_links(fields, events, blueprint, sources, files):
    graphics, explicit = sources
    links = defaultdict(set)
    for field in ('iconID', 'graphicID'):
        edits = id_changes(events, field)
        ids = {fields.get(field)} | {value for _, old, new in edits for value in (old, new)}
        for value in sorted(ids - {None}):
            if field == 'graphicID':
                paths = graphics.get((value, blueprint), ())
            elif value in explicit:
                paths = [explicit[value]]
            else:
                continue
            for path in sorted(paths):
                entries = files[path]
                for pos in observed_files(events, entries):
                    index = entries[pos][0]
                    if not edits or value in historic_id(fields.get(field), edits, index):
                        links[path].add(pos)
    return links


def daily_fleet(root, patches, candidates, parts, items, cache, *, offline=False, batch_size=16):
    from fleet_archive import FleetArchive
    archive = FleetArchive(root)
    indices = patch_indices(patches)
    watermark = archive.watermark
    completed = list(archive.completed_ids())
    if not completed or watermark not in patches or completed[-1] > watermark:
        raise ValueError('Missing or inconsistent fleet archive watermark')

    def attach(index, reports):
        for tid, report in reports.items():
            if tid not in items:
                items[tid] = [tid, '', '', -1, -1, None, 0, 0]
                parts.setdefault(tid // 500, {})[tid] = ['', {}, [], [], []]
            detail = parts[tid // 500][tid]
            if len(detail) == 5:
                detail.append({})
            detail[5][str(index)] = report

    # Rebuild by identity, independent of today's icon links and ship roster.
    counts = Counter()
    for expected, (patch, reports) in zip(reversed(completed), archive.iter_reports(), strict=True):
        if patch != expected or tuple(patch) not in indices:
            raise ValueError(f'Missing or inconsistent archived patch: {expected}')
        counts.update(check_fleet(patch, reports, reports, allow_protected=True))
        counts['reused'] += len(reports)
        attach(indices[tuple(patch)], reports)

    # Never apply the CLI's per-run budgets to a new daily trigger. Resume
    # completed batches, retry unusable checkpoints and validate before append.
    fresh = sorted((i for i in candidates if patches[i] > watermark), key=patches.__getitem__)
    additions = []
    for i in fresh:
        from history_assets import ProtectedBinaryIndex
        roster = candidates[i]
        try:
            stats = collect(patches, parts, {i: roster}, cache, offline=offline, batch_size=batch_size,
                            for_archive=True, max_types=len(roster))
        except ProtectedBinaryIndex as exc:
            if type(exc.build) is not int or exc.build not in patches[i][1:3]:
                raise
            reports, checked = load_fleet(cache, patches[i], roster, [exc.build])
            counts.update(checked)
            counts.update(pairs=1, attempted=checked['protected'], reused=len(roster)-checked['protected'])
            attach(i, reports)
            print(f"Protected gap {patches[i]}: {exc}, {checked['protected']} ships", flush=True)
        else:
            reports = {tid: parts[tid // 500][tid][5][str(i)] for tid in roster}
            counts.update(check_fleet(patches[i], reports, roster))
            counts.update({k: stats.get(k, 0) for k in ('attempted', 'pairs', 'reused')})
        additions.append((patches[i], reports))
    for patch, reports in additions:
        archive.append(patch, reports)
        completed.append(patch)
    latest = max(patches)
    if latest > watermark:
        archive.publish(completed, latest)
    print('Fleet archive:', dict(counts), flush=True)
    return dict(counts)


def build(timeline, state, site, work, icon_zip, icon_cache, *,
          asset_cache=None, fleet=True, offline=False, archive=None, **options):
    patches, changes, files, names = timeline
    data, icons = site / 'data', site / 'icons'
    for folder in (data, icons):
        folder.mkdir(parents=True, exist_ok=True)
    for source in ('index.html', 'app.js', 'style.css', 'horizon.svg'):
        shutil.copyfile(Path(__file__).with_name(source), site / source)

    db = readonly(work / 'db/item_db.sqlite')
    categories = {-1: ['仅历史', 'Historical only']}
    groups = {-1: ['未归类', 'Unclassified']}
    items = {}
    attrs = defaultdict(list)
    labels = {}
    with ZipFile(icon_zip) as images:
        copied = set()
        for tid, zh, en, cat, cat_zh, cat_en, gid, group_zh, group_en, filename in db.execute(
                '''SELECT type_id,zh_name,en_name,categoryID,category_zh_name,category_en_name,
                          groupID,group_zh_name,group_en_name,icon_filename FROM types'''):
            categories[cat] = bilingual(cat_zh, cat_en) or str(cat)
            groups[gid] = bilingual(group_zh, group_en) or str(gid)
            if filename and filename not in copied:
                if Path(filename).name != filename or not filename.endswith('.png'):
                    raise ValueError(filename)
                (icons / filename).write_bytes(images.read(filename))
                copied.add(filename)
            items[tid] = [tid, zh or '', en or '', cat, gid, filename]
    for aid, zh, en, attr in db.execute('SELECT attribute_id,zh_name,en_name,attribute_key FROM dogmaAttributes'):
        labels[aid] = [zh, en or attr, attr]
    for tid, aid, value in db.execute('SELECT type_id,attribute_id,value FROM typeAttributes ORDER BY attribute_id'):
        if aid in labels:
            attrs[tid].append([aid, value])
    db.close()
    sources = icon_sources(work, files)
    details = {}
    fields = ('mass', 'volume', 'capacity', 'packagedVolume', 'radius', 'portionSize',
              'basePrice', 'techLevel', 'metaLevel', 'graphicID', 'iconID', 'marketGroupID', 'published')
    for row in rows(work / 'types.jsonl'):
        tid = row['_key']
        desc = row.get('description', {})
        text = bilingual(re.sub(r'<[^>]*>', '', desc.get('zh') or ''),
                         re.sub(r'<[^>]*>', '', desc.get('en') or ''))
        details[tid] = [text, {name: row[name] for name in fields if name in row}]
    if set(details) != set(items):
        raise ValueError('Current SDE and dogma catalog disagree')
    current = len(items)
    for tid, events in changes.items():
        if events and tid not in items:
            items[tid] = [tid, '', names.get(tid, ''), -1, -1, None]

    resources, path_ids, examples = [], {}, set()
    parts = defaultdict(dict)
    for tid, item in sorted(items.items()):
        events = changes.get(tid, [])
        paths = []
        direct = {event[0] for event in events}
        detail = details.get(tid, ['', {}])
        links = icon_links(detail[1], events, item[3] == 9, sources, files)
        for path in links:
            entries = files.get(path, [])
            visible = sorted(links[path])
            if path not in path_ids:
                path_ids[path] = len(resources)
                resources.append([path, entries])
            paths.append([path_ids[path], visible] if len(visible) != len(entries) else [path_ids[path]])
            if tid in (23911, 23913, 23915, 24483, 601, 587, 670, 638):
                examples.update(value for event in entries for value in event[1:3] if value)
        item.extend([len(direct), 0])
        parts[tid // 500][tid] = [*detail, attrs[tid], events, paths]
    candidates = discover(parts, items, resources, fleet=fleet)
    cache = asset_cache or icon_cache.parent / 'assets'
    if archive is not None:
        if not fleet:
            raise ValueError('Archive export requires fleet mode')
        state['assets'] = daily_fleet(archive, patches, candidates, parts, items, cache,
                                      offline=offline, batch_size=options.get('batch_size', 16))
    elif fleet and options.get('max_types') == 0:
        state['assets'] = dict(pending=sum(map(len, candidates.values())))
    else:
        state['assets'] = collect(patches, parts, candidates, cache, fleet=fleet, offline=offline, **options)
    for part, payload in parts.items():
        write_script(data / f'{part}.js', f'window.parts[{part}]', payload)
    icon_cache.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(6) as pool:
        cached = list(filter(None, pool.map(
            lambda resource: historical_icon(icon_cache, icons, resource, offline=offline), sorted(examples))))
    sizes = file_sizes(patches, resources, changes, icons, icon_cache.parent / 'file-sizes.json', offline=offline)
    write_script(data / 'catalog.js', 'window.archive', dict(
        patches=patches, categories=categories, groups=groups, labels=labels, items=list(items.values()),
        resources=resources, fileSizes=sizes, cached=cached, current=current,
        build=state['build'], pathBuild=None))
    print('current', current, 'total', len(items), 'changes', sum(map(len, changes.values())),
          'linked paths', len(resources), 'local historical icons', len(cached), 'of', len(examples))
