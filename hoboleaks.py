"""Extract directly attributed type changes and exact file observations from TQ patch pages."""
from collections import defaultdict
from datetime import datetime, timedelta
import re

from lxml import html

KEY = re.compile(r'([a-f0-9]{2}/[a-f0-9]{16}_[a-f0-9]{32})', re.I)
TYPE = re.compile(r'^\s*(\d+)\s*[-–]')
ATTRIBUTE = re.compile(r'^\s*([^:\n]+):\s*(.*?)\s*=>\s*(.*)$')
ITEM_USE = re.compile(r'(Name|Description) of item (?:[^\n]*?\()?(\d+)(?=\)|\s|$)', re.I)
PAIRS = {'Traits': '特性', 'Blueprints': '蓝图', 'Reprocessing': '再处理', 'Expert Systems': '专家系统'}


def timestamp(content):
    match = re.search(rb'Generated @ ([\d-]+ [\d:]+) (CET|EVE Time)', content)
    if not match:
        raise ValueError('Missing Hoboleaks timestamp')
    stamp = datetime.fromisoformat(match[1].decode())
    if match[2] == b'CET':
        stamp -= timedelta(hours=1)
    return stamp.isoformat()


def key(url):
    match = KEY.search(url or '')
    return match[1].lower() if match else ''


def clean(cell):
    return '\n'.join(line.strip() for line in cell.text_content().splitlines() if line.strip())


def parse(content):
    changes, files, names = defaultdict(list), [], {}
    stamp = timestamp(content)
    doc = html.fromstring(content, parser=html.HTMLParser(encoding='utf-8', huge_tree=True))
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
                if not path.endswith(('.dds', '.gr2', '.png')):
                    continue
                after = key(anchor.get('href'))
                if not after:
                    continue
                images = row.xpath('.//img/@data-src')
                before = key(images[0]) if len(images) > 1 else ''
                files.append([path, before, after, row.get('id', '')])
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
                        changes[int(use[2])].append(['文本', field, clean(cells[1]), clean(cells[2]), cid])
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
                    records.append([kind, field, old, new, cid])

            if added or title == 'Removed Items':
                old, new = ('未收录', '已收录') if added else ('已收录', '未收录')
                emit('物品', '收录状态', old, new)
                if added:
                    emit('文本', '名称', '', names.get(tid, ''))
                    emit('文本', '描述', '', clean(cells[-3]))
                    attributes = clean(cells[-1])
                    for attr in ('iconID', 'graphicID', 'groupID', 'published', 'mass', 'volume', 'capacity'):
                        match = re.search(r'\b' + attr + r':\s*([^\n]+)', attributes)
                        if match:
                            emit('图标' if attr == 'iconID' else '属性', attr, '', match[1])
                    image = row.find('.//img')
                    if image is not None:
                        emit('图标', '收录图标', '', key(image.get('src')))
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

    return stamp, changes, files, names


def merge(pages):
    """Assign ordinals and infer file predecessors only after sorting all current pages."""
    changes, files, names, patches = defaultdict(list), defaultdict(list), {}, []
    for page, (stamp, _, _, _) in pages.items():
        stem = page.removesuffix('.html')
        previous, build = map(int, stem.split('_')[1].split('-'))
        patches.append([stamp, previous, build, stem])
    patches.sort()
    for index, (_, _, _, stem) in enumerate(patches):
        _, events, observations, titles = pages[stem + '.html']
        names.update((int(tid), title) for tid, title in titles.items())
        for tid, rows in events.items():
            changes[int(tid)].extend([index, *row] for row in rows)
        for path, old, new, cid in observations:
            records = files[path]
            if not old and records:
                old = records[-1][2]
            if old != new:
                records.append([index, old, new, cid])
    return patches, changes, files, names
