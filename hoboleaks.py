"""Extract directly attributed type changes and exact file observations from TQ patch pages."""
from collections import defaultdict
from datetime import datetime, timedelta
import gzip
import json
from pathlib import Path
import re
import sys

from lxml import html

KEY = re.compile(r'([a-f0-9]{2}/[a-f0-9]{16}_[a-f0-9]{32})', re.I)
TYPE = re.compile(r'^\s*(\d+)\s*[-–]')
ATTRIBUTE = re.compile(r'^\s*([^:\n]+):\s*(.*?)\s*=>\s*(.*)$')
ITEM_USE = re.compile(r'(Name|Description) of item (?:[^\n]*?\()?(\d+)(?=\)|\s|$)', re.I)
PAIRS = {'Traits': '特性', 'Blueprints': '蓝图', 'Reprocessing': '再处理', 'Expert Systems': '专家系统'}


def metadata(path):
    previous, build = map(int, path.stem.split('_')[1].split('-'))
    match = re.search(rb'Generated @ ([\d-]+ [\d:]+) (CET|EVE Time)', path.read_bytes())
    stamp = datetime.fromisoformat(match[1].decode())
    if match[2] == b'CET':
        stamp -= timedelta(hours=1)
    return (stamp.isoformat(), previous, build)


def key(url):
    match = KEY.search(url or '')
    return match[1].lower() if match else ''


def clean(cell):
    return '\n'.join(line.strip() for line in cell.text_content().splitlines() if line.strip())


def parse(page, index, changes, files, names):
    doc = html.fromstring(page.read_bytes(), parser=html.HTMLParser(encoding='utf-8', huge_tree=True))
    for table in doc.xpath('//table[not(ancestor::table)]'):
        title = (table.getparent().xpath('summary/text()') or [''])[0].split(' (')[0].strip()
        title = title.replace(' BETA', '').removeprefix('Changed ')
        rows = table.xpath('./tr|./tbody/tr|./thead/tr')[1:]
        if not rows:
            continue
        if title in ('New Files', 'Files'):
            for row in rows:
                anchor = row.find('.//a')
                if anchor is None:
                    continue
                path = clean(anchor).lower().removeprefix('res:/')
                if not path.endswith(('.dds', '.gr2', '.png', '.black')):
                    continue
                after = key(anchor.get('href'))
                if not after:
                    continue
                records = files[path]
                images = row.xpath('.//img/@data-src')
                before = key(images[0]) if len(images) > 1 else ''
                if not before and records:
                    before = records[-1][2]
                if before != after:
                    records.append([index, before, after, row.get('id', '')])
            continue
        if title not in PAIRS and title not in ('New Items', 'Removed Items', 'Strings', 'String Changes',
                'Attributes per Type', 'Attribute Changes per Type', 'Effects per Type', 'Effect Changes per Type'):
            continue
        for elem in table.xpath('.//br|.//li|.//ul'):
            elem.tail = '\n' + (elem.tail or '')
        for summary in table.xpath('.//summary'):
            summary.drop_tree()
        for row in rows:
            cells = row.findall('td')
            cid = row.get('id', '')
            if len(cells) < 2:
                continue
            if title in ('Strings', 'String Changes'):
                if len(cells) >= 5:
                    for use in ITEM_USE.finditer(clean(cells[-1])):
                        field = '名称' if use[1].lower() == 'name' else '描述'
                        changes[int(use[2])].append([index, '文本', field, clean(cells[1]), clean(cells[2]), cid])
                continue
            added = title == 'New Items'
            first = cells[-4] if added and len(cells) >= 4 else cells[0]
            identity = TYPE.match(clean(first))
            if not identity and (added or title == 'Removed Items'):
                identity = re.search(r'\btypeID:\s*(\d+)', clean(cells[-1]))
            if not identity:
                continue
            tid = int(identity[1])
            name = first.findtext('b') or TYPE.sub('', clean(first)).split('\n')[0]
            if name:
                names[tid] = name.strip()
            records = changes[tid]

            def emit(kind, field, old, new):
                if old != new:
                    records.append([index, kind, field, old, new, cid])

            if added or title == 'Removed Items':
                old, new = ('未收录', '已收录') if added else ('已收录', '未收录')
                emit('物品', '收录状态', old, new)
                if added:
                    emit('文本', '名称', '', names.get(tid, ''))
                    emit('文本', '描述', '', clean(cells[-3]))
                    for attr in ('iconID', 'graphicID', 'groupID', 'published', 'mass', 'volume', 'capacity'):
                        match = re.search(r'\b' + attr + r':\s*([^\n]+)', clean(cells[-1]))
                        if match:
                            emit('图标' if attr == 'iconID' else '属性', attr, '', match[1])
                    image = key(row.find('.//img').get('src')) if row.find('.//img') is not None else ''
                    if image:
                        emit('图标', '收录图标', '', image)
            elif title in PAIRS and len(cells) >= 3:
                emit('资料', PAIRS[title], clean(cells[1]), clean(cells[2]))
            elif title.startswith('Effect'):
                enabled = None
                for line in clean(cells[1]).splitlines():
                    if line.lower().startswith(('added', 'removed')):
                        enabled = line.lower().startswith('added')
                    elif enabled is not None:
                        emit('效果', line, '无' if enabled else '有', '有' if enabled else '无')
            else:
                for line in clean(cells[1]).splitlines():
                    match = ATTRIBUTE.match(line)
                    if match:
                        emit('图标' if match[1].lower() == 'iconid' else '属性', *match.groups())


def extract(root, output):
    changes, files, names, patches = defaultdict(list), defaultdict(list), {}, []
    pages = [page for page in root.glob('Tranquility_*-*.html')
             if not page.with_name(page.stem + '_Fixed.html').is_file()]
    for meta, page in sorted((metadata(page), page) for page in pages):
        parse(page, len(patches), changes, files, names)
        patches.append((*meta, page.stem))
    if not patches:
        raise ValueError('No Tranquility comparisons')
    print(patches[0], patches[-1], len(patches), 'items', len(changes), 'paths', len(files), flush=True)
    with gzip.open(output, 'wt', compresslevel=3) as stream:
        json.dump([patches, changes, files, names], stream, ensure_ascii=False)
    return patches


if __name__ == '__main__':
    extract(Path(sys.argv[1]), Path(sys.argv[2]))
