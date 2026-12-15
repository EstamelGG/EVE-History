"""Resolve default SOF and icon metadata within one verified client build.

read_app supplies decompressed bytes by basename. No client code, external
schemas, SKIN selections, current SDE data or other builds participate.
"""
from bisect import bisect_right
from contextlib import closing
from hashlib import md5, sha256
from http.client import HTTPException
import json
import math
import re
import sqlite3
import struct
import zlib


def _check(condition, message='invalid metadata layout'):
    if not condition:
        raise ValueError(message)


def _uint(data, at, size=4):
    _check(0 <= at <= len(data) - size, 'out-of-range integer')
    return int.from_bytes(data[at:at + size], 'little')


def _id(value):
    _check(type(value) is int and 0 <= value <= 0x7fffffff, 'invalid ID')
    return value


def _unique(pairs):
    result = dict(pairs)
    _check(len(result) == len(pairs), 'duplicate JSON field')
    return result


def _types_sqlite(data):
    """Read only an ordinary cache table in a private, disposable database."""
    _check(data.startswith(b'SQLite format 3\0') and data[18:20] == b'\1\1',
           'unsupported SQLite header')
    rows = {}
    with closing(sqlite3.connect(':memory:')) as db:
        db.deserialize(data)
        db.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, 0)
        db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 65536)
        db.setlimit(sqlite3.SQLITE_LIMIT_COLUMN, 64)
        if hasattr(db, 'setconfig'):
            db.setconfig(sqlite3.SQLITE_DBCONFIG_DEFENSIVE, True)
            db.setconfig(sqlite3.SQLITE_DBCONFIG_ENABLE_LOAD_EXTENSION, False)
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('PRAGMA query_only=ON')
        db.execute('PRAGMA temp_store=MEMORY')
        budget = iter(range(2000))
        db.set_progress_handler(lambda: next(budget, None) is None, 1000)
        schema = db.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='cache' AND rootpage>0"
        ).fetchone()
        _check(schema and isinstance(schema[0], str) and re.match(r'CREATE\s+TABLE\s+', schema[0], re.I),
               'missing ordinary cache table')
        columns = db.execute("PRAGMA main.table_xinfo('cache')").fetchall()
        _check({c[1] for c in columns} >= {'key', 'value'} and all(c[6] == 0 for c in columns),
               'unsupported cache columns')

        def authorize(action, table, column, database, source):
            if action == sqlite3.SQLITE_SELECT:
                return sqlite3.SQLITE_OK
            if (action == sqlite3.SQLITE_READ and database == 'main' and source is None
                    and table == 'cache' and column in ('key', 'value')):
                return sqlite3.SQLITE_OK
            return sqlite3.SQLITE_DENY

        db.set_authorizer(authorize)
        for key, value in db.execute('SELECT key, value FROM main.cache'):
            _check(len(rows) < 200000 and isinstance(value, (str, bytes)))
            item = json.loads(value, object_pairs_hook=_unique)
            _check(isinstance(item, dict))
            tid = _id(item.get('typeID'))
            _check(str(tid) == str(key) and tid not in rows, 'inconsistent type key')
            rows[tid] = tuple(_id(item[k]) if k in item else None for k in ('graphicID', 'iconID'))
    return rows.__getitem__


# The early graphic layouts end in a uint64 presence mask, including the
# first two tagged versions. 1396960 moves the folder into a nested record.
_UNTAGGED, _FOLDER_FIRST, _HULL_FIRST = range(3)

# Schema identifiers and record widths, grouped by the observed wire layout.
# Through 1431049 the tag occupies the first word. Later files prefix the
# payload with a schema ID and an opaque 8-byte value. Pointers are relative
# to the payload, whose first uint64 then gives its remaining byte count.
_FORMATS = {
    'types': {
        'f651bbb97a66ee8c97305572880850df': (136, 2022),
        '4f25d0f64115864bd8c4f58da09c1758': (152, 2026),
    },
    'graphicids': {
        '1f2a8f5500000000': (128, _FOLDER_FIRST),
        '6e16e29b00000000': (136, _HULL_FIRST),
        '4b9d392b00000000': (152, 2018),
        'bb4e2f2e00000000': (152, 2019),
        '8eed6a1000000000': (152, 2019),
        'cf147e2b00000000': (136, 2019),
        '41c7898000000000': (152, 2020),
        '2279774b6e3bf29b7208d544ab6b1571': (152, 2021),
        '64e409a5a9c5dafb6437287eeff318e5': (160, 2022),
    },
    'iconids': {
        '11f9cf3500000000': (32, 2018),
        '7f2d852900000000': (48, 2018),
        'c543957100000000': (48, 2019),
        'e063c32600000000': (48, 2019),
        '196dd18500000000': (48, 2019),
        '2b5f52ca00000000': (32, 2020),
        'e62746ff0dc540cc73e06fca63926f29': (32, 2021),
    },
    'graphicmaterialsets': {
        '6dacb7ba00000000': (168, 2018),
        '085c3bed00000000': (168, 2019),
        '408cfd05b7fa4a733140a35d37938146': (168, 2021),
        'd4be14e0ea29849f11770cb17b9f4166': (168, 2022),
    },
}

_GRAPHIC_2020 = ((64, 0x400), (24, 0x10), (32, 0x20), (72, 0x1000))
# The 2279774b... tag spans two independent changes. Presence bits moved
# at 1873232, while the pointers were still in the old order through 1898205.
_GRAPHIC_2021_VARIANTS = (
    _GRAPHIC_2020,
    ((64, 0x400), (24, 0x200), (32, 0x1000), (72, 0x100)),
    ((72, 0x400), (64, 0x200), (80, 0x1000), (48, 0x100)),
)
# e62746ff... also spans the mask change at 1873232 and the pointer
# reorder at 1899691. The other string is a description, not an icon.
_ICON_2021_VARIANTS = ((16, 4), (16, 1), (8, 1))

_SLOTS = ('material1', 'material2', 'material3', 'material4')
_COLORS = ('colorHull', 'colorPrimary', 'colorSecondary', 'colorWindow')
_CUSTOM = ('custommaterial1', 'custommaterial2')
# String pointers in wire order, paired with the bit index in the presence mask.
# Skip the description. The remaining fields are from the default set only.
_OLD_SET = ((None, 1), ('sofPatternName', 2), ('sofFactionName', 4),
            ('custommaterial1', 5), ('custommaterial2', 6),
            *zip(_SLOTS, range(7, 11)), ('resPathInsert', 12), ('sofRaceHint', 13))
_NEW_SET = tuple(zip((*_CUSTOM, None, *_SLOTS, 'resPathInsert', 'sofFactionName',
                      'sofPatternName', 'sofRaceHint'), range(4, 15)))
# 1873232 assigns the new bits but retains the previous string and RGBA
# order. The tuple records string fields, color mask and color index XOR.
_TRANSITION_SET = tuple((name, dict(_NEW_SET)[name]) for name, _ in _OLD_SET)
_EARLY_MATERIAL_LAYOUT = (_OLD_SET, 0x4809, 1)
_LATE_MATERIAL_LAYOUT = (_NEW_SET, 0xf, 0)
_VARIANTS_2021 = {
    'graphicids': _GRAPHIC_2021_VARIANTS,
    'iconids': _ICON_2021_VARIANTS,
    'graphicmaterialsets': (_EARLY_MATERIAL_LAYOUT, (_TRANSITION_SET, 0xf, 1), _LATE_MATERIAL_LAYOUT),
}


def _color(data, at):
    rgba = list(struct.unpack_from('<4f', data, at))
    _check(all(map(math.isfinite, rgba)), 'non-finite material color')
    return rgba


class _Binary:
    """Index validated buckets once. Decode only the requested records."""

    def __init__(self, kind, data):
        self.kind = kind
        formats = _FORMATS[kind]
        signature = data[:16].hex()
        if signature not in formats:
            signature = data[:8].hex()
        # 1228281, 1271564 and 1275090 have no schema tag. All pointers
        # include an absent first word. Validate every row before accepting.
        untagged = kind == 'graphicids' and data[:8] == struct.pack('<Q', 24)
        if untagged:
            data = bytes(8) + data
            self.width, self.layout = 136, _UNTAGGED
        else:
            _check(signature in formats, f'unsupported FSD schema {signature}')
            self.width, self.layout = formats[signature]
        start = 0 if self.layout <= 2018 else len(signature) // 2 + 8
        # 1451894 -> 1457944 kept the material schema and 168-byte rows,
        # but added an 8-byte opaque word and a payload length. The old
        # table pointer is at +8; the prefixed table uses +24 instead.
        if kind == 'graphicmaterialsets' and signature == '6dacb7ba00000000':
            start = 0 if _uint(data, 8, 8) == 24 else 16
        self.data = memoryview(data)[start:]
        if start:
            _check(self.q(0) == len(self.data) - 8, 'incorrect FSD size')
        _check(self.q(8) == 24, 'invalid FSD table pointer')
        total, count = self.q(16), self.q(24)
        _check(0 < count <= 200000 and total <= 200000 and 32 + 8 * count <= len(self.data))
        self.buckets = [self.q(32 + 8 * i) for i in range(count)]
        self.ends = []
        self.rows = {}
        end = 32 + 8 * count
        for i, bucket in enumerate(self.buckets):
            _check(bucket >= end and bucket % 8 == 0, 'invalid FSD bucket')
            size = self.q(bucket)
            end = bucket + 8 + size * self.width
            _check(size <= total - len(self.rows) and end <= len(self.data), 'invalid FSD count')
            self.ends.append(end)
            for at in range(bucket + 8, end, self.width):
                key = _id(self.q(at))
                _check(key % count == i and key not in self.rows, 'invalid or duplicate FSD key')
                self.rows[key] = at
        _check(len(self.rows) == total, 'incorrect FSD row count')
        if self.layout == 2021:
            # Select once for the entire table. Sparse rows may individually
            # satisfy multiple variants. Never switch layouts on lookup failure.
            matches = []
            for variant in _VARIANTS_2021[kind]:
                self.variant = variant
                try:
                    for key in self.rows:
                        self[key]
                except ValueError:
                    continue
                matches.append(variant)
            label = {'graphicids': 'graphic', 'iconids': 'icon', 'graphicmaterialsets': 'material'}[kind]
            _check(len(matches) == 1, f'invalid or ambiguous FSD {label} layout')
            self.variant = matches[0]
        elif kind == 'iconids':
            self.variant = (32, 16) if self.width == 48 else (16, 4)
        elif kind == 'graphicmaterialsets':
            self.variant = _EARLY_MATERIAL_LAYOUT if self.layout < 2021 else _LATE_MATERIAL_LAYOUT
        if untagged:
            _check(0 < total <= 20000 and self.buckets[0] == 32 + 8 * count)
            for key in self.rows:
                self[key]

    def q(self, at):
        return _uint(self.data, at, 8)

    def string(self, at):
        target = self.q(at)
        i = bisect_right(self.buckets, target) - 1
        _check(i >= 0 and target >= self.ends[i] and target % 8 == 0, 'invalid FSD string pointer')
        limit = self.buckets[i + 1] if i + 1 < len(self.buckets) else len(self.data)
        size = self.q(target)
        _check(size <= 4096 and target + 8 + size <= limit, 'invalid FSD string length')
        return bytes(self.data[target + 8:target + 8 + size]).decode('utf8')

    def __getitem__(self, key):
        p = self.rows[key]

        def u(offset):
            return _uint(self.data, p + offset)

        mask = u(self.width - 4)
        if self.kind == 'types':
            _check(u(self.width - 24) == key, 'inconsistent type key')
            offset, bit = (72, 0x20) if self.layout == 2022 else (80, 0x40)
            values = []
            for off, flag in ((offset, bit), (offset + 8, bit << 1)):
                value = _id(u(off))
                _check(mask & flag or value == 0, 'inconsistent type flags')
                values.append(value if mask & flag else None)
            return tuple(values)
        if self.kind == 'iconids':
            off, flag = self.variant
            _check(mask < (32 if self.width == 48 else 8), 'unsupported icon flags')
            _check(mask & flag, 'missing icon file')
            path = self.string(p + off)
            _resource(path)
            return path
        if self.kind == 'graphicmaterialsets':
            return self.materials(p)

        # Each pair is (string pointer offset, presence bit), in the order
        # hull, faction, race, icon folder. 2018/19 store folder flags separately.
        folder_flags = None
        if self.layout in (_UNTAGGED, _FOLDER_FIRST, _HULL_FIRST):
            mask = self.q(p + self.width - 8)
            _check(mask < (0x1000 if self.layout == _UNTAGGED else 0x800),
                   'unsupported early graphic flags')
            if self.layout == _HULL_FIRST:
                fields = ((8, 2), (16, 8), (24, 16), (56, 0x400))
                _check(self.q(p + 64) == int(bool(mask & 0x400)), 'inconsistent folder flags')
            else:
                fields = ((56, 0x400), (16, 8), (24, 16), (8, 1))
            material_bit = 0x200
        elif self.layout < 2020:
            _check(mask < 0x1000, 'unsupported graphic flags')
            if self.width == 136:
                # 1604553 has 240 rows with the outer bit set but no folder.
                # Only the nested flag at +64 denotes an actual path.
                folder_flags = self.q(p + 64)
                _check(folder_flags in (0, 1) and (not folder_flags or mask & 0x800),
                       'inconsistent folder flags')
                folder = (56, 1)
            else:
                folder_flags = self.q(p + 80)
                _check(folder_flags < 8, 'unsupported folder flags')
                folder = (64, 2)
            fields = ((48, 0x200), (8, 8), (16, 16), folder)
            material_bit = 0x400
        elif self.layout == 2020:
            fields = _GRAPHIC_2020
            material_bit = 0x800
        elif self.layout == 2021:
            fields = self.variant
            folder_offset, folder_bit = fields[-1]
            _check(mask < 0x2000 and self.q(p + folder_offset + 8) == int(bool(mask & folder_bit)),
                   'inconsistent graphic or folder flags')
            material_bit = 0x800
        else:
            fields = ((72, 0x400), (64, 0x200), (88, 0x2000), (48, 0x100))
            material_bit = 0x1000
        values = []
        for index, (off, flag) in enumerate(fields):
            flags = folder_flags if index == 3 and folder_flags is not None else mask
            value = self.string(p + off)
            _check(bool(flags & flag) == bool(value), 'inconsistent graphic flags')
            values.append(value or None)
        material = _id(u(self.width - (12 if self.layout < 2018 else 8)))
        _check(bool(material) == bool(mask & material_bit), 'inconsistent material flags')
        return (*values, material or None)

    def materials(self, p):
        # Matched by key and value against 1431049's parallel .static table.
        fields, color_mask, color_xor = self.variant
        flags = self.q(p + 160)
        _check(flags < 1 << 15, 'unknown material or pattern flags')
        result = {}
        for i, (name, bit) in enumerate(fields, 1):
            if name is None:
                continue
            at = p + 8 * i
            present = flags & (1 << bit)
            if not present and not self.q(at):
                continue
            try:
                value = self.string(at)
            except ValueError as exc:
                raise ValueError(f'cannot read {name}: {exc}') from exc
            _check(not value or present, f'unexpected {name} without presence flag')
            # 085c3bed... stores a pointed, zero-length faction for sets
            # 2649/2655. An empty override supplies no faction name.
            empty_faction = self.layout == 2019 and name == 'sofFactionName'
            if present and not empty_faction and name not in ('sofRaceHint', 'resPathInsert'):
                _check(value, f'empty {name} with presence flag')
            if value:
                result[name] = value
        # In these builds all four colors are either supplied together or absent.
        if flags & color_mask:
            _check(flags & color_mask == color_mask, 'unsupported partial material colors')
            for i, name in enumerate(_COLORS):
                result[name] = _color(self.data, p + 96 + 16 * (i ^ color_xor))
        return result


# Embedded schemas are serialized Python objects. Match the exact bytes of
# known schemas without deserializing them. None marks an unused field.
_EARLY_GRAPHIC = (None, None, 'race', 'hull', 'faction')
_EARLY_MATERIAL = (*_COLORS, 'sofFactionName', 'sofRaceHint', *_SLOTS, *_CUSTOM,
                   'resPathInsert', 'sofPatternName')
_SCHEMAS = {
    'graphicids': {
        # 1127751 predates the materialSetID field. Its bit 5 is collisionFile.
        '21c8c2b5c64c7213be2e1f25bbef60116239f8257664263d0876dbba430586dd':
            (*_EARLY_GRAPHIC, None, 'folder', *([None] * 5)),
        '48e9968583acef418c40e3deba299e2e8f5c197487a322edc1233b9dc356cd97':
            (*_EARLY_GRAPHIC, 'materialSetID', None, 'folder', *([None] * 5)),
        # 1226572 adds usedInCode immediately after iconFolder.
        'd481c0acd25bb3808a22a6d86a75b534e152fa52ae69ca02cffdba20b76c4d58':
            (*_EARLY_GRAPHIC, 'materialSetID', None, 'folder', *([None] * 6)),
    },
    'graphicmaterialsets': {
        '6e225da6d53cd13918bfc43949f73a9dfaa6fc5cf1fb769e1b3c56217b032c40': _EARLY_MATERIAL,
        '44112342d95445cd9cda266afffbe421f2d4bedb999feae9912a3eda8651af39':
            (None, *_EARLY_MATERIAL),
        'dfaeb44ee819f8b3a3f8c52e812eda2f70c69b38608ae602b53947814e979a0a':
            (None, *_EARLY_MATERIAL),
    },
}


class _Static:
    def __init__(self, kind, data):
        self.data = memoryview(data)
        self.kind = kind
        if kind == 'iconids':
            # The early client stored the icon schema separately.
            start = 0
            self.fields = ('iconFile', None, None, None, None)
        else:
            start = 4 + _uint(data, 0)
            _check(4 < start <= min(65536, len(data)), 'invalid static schema length')
            digest = sha256(data[4:start]).hexdigest()
            self.fields = _SCHEMAS[kind].get(digest)
            _check(self.fields, 'unsupported static schema')
        base = start + 4
        _check(_uint(data, start) == len(data) - base, 'incorrect static size')
        footer = len(data) - 4 - _uint(data, len(data) - 4)
        _check(footer >= base)
        total = _uint(data, footer)
        _check(total <= 200000 and footer + 4 + 12 * total == len(data) - 4, 'invalid static footer')
        self.rows = {}
        end = base
        for key, offset, size in struct.iter_unpack('<III', self.data[footer + 4:-4]):
            _check(base + offset == end and 8 <= size <= footer - end, 'invalid static record')
            _check(key not in self.rows, 'duplicate static key')
            self.rows[_id(key)] = end, end + size
            end += size
        _check(end == footer)

    def __getitem__(self, key):
        start, end = self.rows[key]
        row = self.data[start:end]
        mask = _uint(row, 0)
        _check(mask < 1 << len(self.fields) and _uint(row, 4) == 0, 'unsupported static flags')
        names = [name for i, name in enumerate(self.fields) if mask & (1 << i)]
        base = 8 + 4 * len(names)
        offsets = [base + _uint(row, 8 + 4 * i) for i in range(len(names))] + [len(row)]
        _check(offsets[0] == base, 'invalid static offset')
        values = {}
        for name, pos, stop in zip(names, offsets, offsets[1:]):
            _check(pos < stop <= len(row), 'invalid static field')
            if name is None:
                continue
            if name == 'materialSetID':
                _check(stop - pos == 4)
                values[name] = _id(_uint(row, pos))
            elif name in _COLORS:
                _check(stop - pos == 16)
                values[name] = _color(row, pos)
            else:
                _check(_uint(row, pos) == stop - pos - 4 <= 4096, 'incorrect static string length')
                values[name] = bytes(row[pos + 4:stop]).decode('utf8')
                if name == 'sofPatternName':
                    _check(values[name], 'empty sofPatternName with presence flag')
        if self.kind == 'iconids':
            _check(values.get('iconFile'), 'missing icon file')
            return values['iconFile']
        if self.kind == 'graphicids':
            return tuple(values.get(k) for k in ('hull', 'faction', 'race', 'folder', 'materialSetID'))
        return {k: v for k, v in values.items() if v}


def _resource(path):
    path = path.replace('\\', '/').lower()
    if path.startswith('res:/') and not path.startswith('res://'):
        path = re.sub('/{2,}', '/', path)
    _check(len(path) <= 1024 and re.fullmatch(r'res:/[a-z0-9_+.\[\] /-]+', path) and
           all(part.strip() not in ('', '.', '..') for part in path[5:].split('/')),
           'invalid icon resource path')
    return path


_INVALID = (ValueError, sqlite3.Error, RecursionError, struct.error)
_ABSENT = object()


class HistoricalGraphics:
    """One instance per build. Only absent files permit trying another format.

    An explicit iconID (including zero) takes precedence over the graphic's
    derived 64px path. The caller can check that path in the resource index.
    Only a complete SOF triple yields DNA. Materials describe explicit default
    overrides, never the optional skins available for a type.
    """

    def __init__(self, read_app, *, shared_tables=None):
        self._read_app = read_app
        self._tables = {}
        self._shared = shared_tables

    def _load(self, kind):
        names = (kind + '.fsdbinary', 'evetypes.static' if kind == 'types' else kind + '.static')
        for name in names:
            try:
                data = self._read_app(name)
            except FileNotFoundError:
                continue
            if self._shared is None:
                return self._parse(kind, name, data)
            key = name, md5(data, usedforsecurity=False).digest()
            if key not in self._shared:
                self._shared[key] = self._parse(kind, name, data)
            return self._shared[key]
        return None, f'Missing metadata: {names[0]} or {names[1]}'

    @staticmethod
    def _parse(kind, name, data):
        try:
            _check(isinstance(data, bytes) and 0 < len(data) <= 64 * 1024 * 1024, 'invalid file size')
            if name.endswith('.fsdbinary'):
                return _Binary(kind, data).__getitem__, name
            if kind == 'types':
                return _types_sqlite(data), name
            return _Static(kind, data).__getitem__, name
        except _INVALID as exc:
            return None, f'{name}: {exc}'

    def _lookup(self, kind, key, warnings):
        if kind not in self._tables:
            try:
                self._tables[kind] = self._load(kind)
            except (OSError, ValueError, HTTPException, zlib.error) as exc:
                # A failed secondary table must not erase a known type or DNA.
                self._tables[kind] = None, f'{kind}: {type(exc).__name__}: {str(exc)[:240]}'
                if kind == 'types':
                    raise
        lookup, info = self._tables[kind]
        if lookup is None:
            warnings.append(info)
            return None
        try:
            return lookup(_id(key))
        except KeyError:
            warnings.append(f'{info}: no record for ID {key}')
            if kind == 'types':
                return _ABSENT
        except _INVALID as exc:
            warnings.append(f'{info}: {exc}')
        return None

    def resolve(self, type_id: int) -> dict:
        warnings = []
        ids = self._lookup('types', type_id, warnings)
        present = None if ids is None else ids is not _ABSENT
        graphic, icon = ids if present else (None, None)
        result = self._resolve(graphic, icon, warnings, from_type=True)
        result['present'] = present
        return result

    def resolve_graphic(self, graphic_id: int) -> dict:
        warnings = ['Graphic-only lookup: typeID association is unverified']
        return self._resolve(graphic_id, None, warnings, from_type=False)

    def _resolve(self, graphic, icon, warnings, from_type):
        result = dict(graphicID=graphic if from_type else None, iconID=icon,
                      iconPath=None, dna=None, warnings=warnings)
        folder = None
        if graphic is not None:
            row = self._lookup('graphicids', graphic, warnings)
            if row is not None:
                result['graphicID'] = graphic
                hull, faction, race, folder, material = row
                triple = (hull, faction, race)
                if all(value and re.fullmatch(r'[a-zA-Z0-9_-]+', value) for value in triple):
                    dna = dict(hull=hull, faction=faction, race=race, materialSetID=material)
                    if material is not None:
                        values = self._lookup('graphicmaterialsets', material, warnings)
                        if not values:
                            warnings.append(f'Cannot verify default materials or pattern for set {material}')
                        else:
                            invalid = [k for k, v in values.items() if k not in _COLORS
                                       and not re.fullmatch(r'[a-zA-Z0-9_-]{1,128}', v)]
                            if invalid:
                                warnings.append(f"Invalid default material or pattern fields: {', '.join(invalid)}")
                            else:
                                dna['materials'] = values
                                if any(k in values for k in _CUSTOM) and 'sofPatternName' not in values:
                                    warnings.append(f'Missing sofPatternName for custom materials in set {material}')
                    result['dna'] = dna
                elif hull or material is not None:
                    warnings.append(f'Incomplete or invalid SOF DNA for graphicID {graphic}')
        path = None
        if icon is not None:
            path = self._lookup('iconids', icon, warnings)
        elif folder:
            path = f"{folder.rstrip('/')}/{graphic}_64.png"
        if path:
            try:
                result['iconPath'] = _resource(path)
            except ValueError as exc:
                warnings.append(str(exc))
        return result
