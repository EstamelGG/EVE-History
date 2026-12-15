"""Package a file:// application. Only hoboleaks.py supplies historical observations."""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from bisect import bisect_right
import gzip
import hashlib
import json
from pathlib import Path
import re
import shutil
import sqlite3
from urllib.request import urlopen
from zipfile import ZipFile
import zlib


def write_script(path, name, payload):
    with path.open('w', encoding='utf8') as stream:
        stream.write(name + '=')
        json.dump(payload, stream, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
        stream.write(';\n')


def rows(path):
    with path.open(encoding='utf8') as stream:
        for line in stream:
            yield json.loads(line)


def readonly(path):
    return sqlite3.connect(path.resolve().as_uri() + '?mode=ro&immutable=1', uri=True)


def bilingual(zh, en):
    return [zh, en] if zh and en and zh != en else zh or en or ''


def historical_icon(cache, folder, resource):
    md5 = resource.split('_')[1]
    target = cache / (md5 + '.png')
    data = target.read_bytes() if target.is_file() else None
    if not data or hashlib.md5(data).hexdigest() != md5:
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


def build(timeline, state, site, work, icon_zip, icon_cache):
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
    sources = defaultdict(set)
    catalog = readonly(work / 'catalog.sqlite')
    if catalog.execute('PRAGMA application_id').fetchone()[0] != state['pathBuild']:
        raise ValueError('Appearance catalog does not match its manifest')
    for tid, path in catalog.execute('''SELECT typeID,path FROM appearanceHistory
            JOIN appearanceFiles USING(snapshotID) JOIN archivedFiles USING(fileID)
            WHERE build = (SELECT MAX(h.build) FROM appearanceHistory h WHERE h.typeID=appearanceHistory.typeID)
            AND (path LIKE '%.gr2' OR path LIKE '%.dds' OR path LIKE '%.png')'''):
        sources[tid].add(path.lower().removeprefix('res:/'))
    catalog.close()
    graphics = {row['_key']: row['iconFolder'].lower().removeprefix('res:/').rstrip('/')
                for row in rows(work / 'graphics.jsonl') if row.get('iconFolder')}
    details = {}
    fields = ('mass', 'volume', 'capacity', 'packagedVolume', 'radius', 'portionSize',
              'basePrice', 'techLevel', 'metaLevel', 'graphicID', 'iconID', 'marketGroupID', 'published')
    for row in rows(work / 'types.jsonl'):
        tid, graphic = row['_key'], row.get('graphicID')
        if graphic in graphics:
            candidate = graphics[graphic] + '/' + str(graphic) + '_64.png'
            if candidate in files:
                sources[tid].add(candidate)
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
        icon_change = any(event[2] == 'iconID' and event[3] for event in events)
        for path in sorted(sources[tid]):
            if path not in files:
                continue
            entries = files[path]
            visible = observed_files(events, entries)
            if not visible:
                continue
            if path not in path_ids:
                path_ids[path] = len(resources)
                resources.append([path, entries])
            paths.append([path_ids[path], visible] if len(visible) != len(entries) else [path_ids[path]])
            if path.endswith('_64.png'):
                icon_change |= any(bool(entries[pos][1]) for pos in visible)
                if tid in (23911, 23913, 23915, 24483, 601, 587, 670, 638):
                    examples.update(value for event in entries for value in event[1:3] if value)
        item.extend([len(direct), int(icon_change)])
        parts[tid // 500][tid] = [*details.get(tid, ['', {}]), attrs[tid], events, paths]
    for part, payload in parts.items():
        write_script(data / f'{part}.js', f'window.parts[{part}]', payload)
    icon_cache.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(6) as pool:
        cached = list(filter(None, pool.map(lambda resource: historical_icon(icon_cache, icons, resource), sorted(examples))))
    write_script(data / 'catalog.js', 'window.archive', dict(
        patches=patches, categories=categories, groups=groups, labels=labels, items=list(items.values()),
        resources=resources, cached=cached, current=current, build=state['build'], pathBuild=state['pathBuild']))
    print('current', current, 'total', len(items), 'changes', sum(map(len, changes.values())),
          'linked paths', len(resources), 'local historical icons', len(cached), 'of', len(examples))
