"""In-memory client metadata fixtures. No network or installed client required."""
from contextlib import closing
from hashlib import sha256
import os
from pathlib import Path
import sqlite3
import struct
import unittest
from unittest.mock import patch

import historical_dna as dna


def sqlite_types(value='{"typeID":28659,"graphicID":3351}', ddl=None):
    with closing(sqlite3.connect(':memory:')) as db:
        db.execute(ddl or 'CREATE TABLE cache (key TEXT PRIMARY KEY, value TEXT)')
        if not ddl:
            db.execute('INSERT INTO cache VALUES (?, ?)', ('28659', value))
        return db.serialize()


def binary(signature, width, key, ints, strings=None):
    """A single FSD bucket with one row and a separate string pool."""
    data = bytearray(struct.pack('<7Q', 0, 24, 1, 1, 40, 1, key)) + bytes(width - 8)
    for off, value in ints.items():
        struct.pack_into('<I', data, 48 + off, value)
    for off, value in (strings or {}).items():
        struct.pack_into('<Q', data, 48 + off, len(data))
        raw = value.encode()
        data.extend(struct.pack('<Q', len(raw)) + raw + bytes(-len(raw) % 8))
    if not signature:
        return bytes(data[8:])
    header = bytes.fromhex(signature)
    if len(header) == 8:
        return header + bytes(data[8:])
    struct.pack_into('<Q', data, 0, len(data) - 8)
    return header + bytes(8) + bytes(data)


def static(key, fields, schema=b''):
    mask = sum(1 << bit for bit in fields)
    offsets = bytearray()
    values = bytearray()
    for _, value in sorted(fields.items()):
        offsets.extend(struct.pack('<I', len(values)))
        if isinstance(value, str):
            value = struct.pack('<I', len(value)) + value.encode()
        values.extend(value)
    row = struct.pack('<II', mask, 0) + offsets + values
    body = row + struct.pack('<5I', 1, key, 0, len(row), 16)
    prefix = struct.pack('<I', len(schema)) + schema if schema else b''
    return prefix + struct.pack('<I', len(body)) + bytes(body)


def types(icon=None):
    fields = {80: 3351, 128: 28659, 148: 0x40}
    if icon is not None:
        fields.update({88: icon, 148: 0xc0})
    return binary('4f25d0f64115864bd8c4f58da09c1758', 152, 28659, fields)


def graphic(material=0, race='amarr', folder='res:/ship/icons'):
    flags = 0x700 | (0x2000 if race else 0) | (0x1000 if material else 0)
    return binary('64e409a5a9c5dafb6437287eeff318e5', 160, 3351,
                  {152: material, 156: flags},
                  {48: folder, 64: 'carthum', 72: 'ab1_t2', 88: race})


def untagged():
    return binary('', 136, 3351, {128: 0xc59},
                  {8: 'res:/ship/icons', 16: 'sarum', 24: 'amarr', 56: 'ab1_t2'})


class TestHistoricalGraphics(unittest.TestCase):
    def build(self, files):
        self.calls = []

        def read(name):
            self.assertRegex(name, r'^[a-z]+\.(static|fsdbinary)$')
            self.calls.append(name)
            if name not in files:
                raise FileNotFoundError(name)
            return files[name]

        return dna.HistoricalGraphics(read)

    def test_sqlite_and_2018_graphic_are_lazy_and_cached(self):
        model = binary('4b9d392b00000000', 152, 3351, {80: 2, 148: 0xa58},
                       {8: 'carthum', 16: 'amarr', 48: 'ab1_t2', 64: 'res:/ship/icons'})
        build = self.build({'evetypes.static': sqlite_types(), 'graphicids.fsdbinary': model})
        self.assertEqual(self.calls, [])
        first = build.resolve(28659)
        self.assertEqual(first, dict(present=True, graphicID=3351, iconID=None, warnings=[],
                                     iconPath='res:/ship/icons/3351_64.png',
                                     dna=dict(hull='ab1_t2', faction='carthum', race='amarr',
                                              materialSetID=None)))
        first['dna']['race'] = 'changed'
        self.assertEqual(build.resolve(28659)['dna']['race'], 'amarr')
        self.assertIsNone(build.resolve(3351)['graphicID'])
        self.assertCountEqual(self.calls, ['types.fsdbinary', 'evetypes.static', 'graphicids.fsdbinary'])

    def test_1226572_static_offsets_and_material(self):
        schema = b'fixture for the usedInCode layout'
        known = dna._SCHEMAS['graphicids']['d481c0acd25bb3808a22a6d86a75b534e152fa52ae69ca02cffdba20b76c4d58']
        model = static(3351, {2: 'amarr', 3: 'ab1_t2', 4: 'sarum', 5: struct.pack('<I', 36),
                              7: 'res:/ship/icons', 8: b'\1'}, schema)
        build = self.build({'evetypes.static': sqlite_types(), 'graphicids.static': model})
        with patch.dict(dna._SCHEMAS['graphicids'], {sha256(schema).hexdigest(): known}):
            result = build.resolve(28659)
        self.assertEqual(result['dna']['materialSetID'], 36)
        self.assertEqual(result['dna']['faction'], 'sarum')
        self.assertEqual(result['iconPath'], 'res:/ship/icons/3351_64.png')
        self.assertNotIn('materials', result['dna'])
        self.assertIn('graphicmaterialsets', result['warnings'][0])

    def test_untagged_136_byte_rows_prefer_binary_over_stale_static(self):
        build = self.build({'evetypes.static': sqlite_types(), 'graphicids.fsdbinary': untagged(),
                            'graphicids.static': b'older table'})
        result = build.resolve(28659)
        self.assertEqual(result['dna']['faction'], 'sarum')
        self.assertEqual(result['warnings'], [])
        self.assertNotIn('graphicids.static', self.calls)

    def test_untagged_rejects_bad_mask_count_or_pointer(self):
        for pos, value in ((8, 2), (16, 2**63), (24, 0), (40 + 8, 48),
                           (40 + 56, 2**63), (40 + 128, 0x1059)):
            with self.subTest(pos=pos):
                data = bytearray(untagged())
                struct.pack_into('<Q', data, pos, value)
                build = self.build({'graphicids.fsdbinary': bytes(data)})
                result = build.resolve_graphic(3351)
                self.assertIsNone(result['dna'])
                self.assertIsNone(result['graphicID'])
                self.assertTrue(any('graphicids.fsdbinary' in w for w in result['warnings']))

    def test_transitional_graphic_records_and_corrupt_flags(self):
        folder = 'res:/dx9/model/ship/caldari/industrial/ci1/icons'
        for signature, width, ints, strings, corrupt in (
            ('1f2a8f5500000000', 128, {116: 385, 120: 0x659},
             {8: folder, 56: 'ci1_t2'}, {8: 48, 116: 0, 120: 0x658, 124: 1}),
            ('6e16e29b00000000', 136, {64: 1, 124: 385, 128: 0x65a},
             {8: 'ci1_t2', 56: folder}, {64: 0, 68: 1, 124: 0, 128: 0x658, 132: 1}),
            ('bb4e2f2e00000000', 152, {80: 7, 144: 385, 148: 0xe58},
             {48: 'ci1_t2', 64: folder}, {80: 5, 144: 0, 148: 0x1e58}),
        ):
            prefixed = width == 152
            faction = 8 if prefixed else 16
            data = binary(signature, width, 2709, ints,
                          {**strings, faction: 'kaalakiota', faction + 8: 'caldari'})
            if prefixed:
                data = data[:8] + bytes(8) + struct.pack('<Q', len(data) - 8) + data[8:]
                with self.assertRaisesRegex(ValueError, 'incorrect FSD size'):
                    dna._Binary('graphicids', data[:-1])
            with self.subTest(signature=signature):
                self.assertEqual(dna._Binary('graphicids', data)[2709],
                                 ('ci1_t2', 'kaalakiota', 'caldari', folder, 385))
            for offset, value in corrupt.items():
                with self.subTest(signature=signature, offset=offset):
                    broken = bytearray(data)
                    struct.pack_into('<I', broken, (64 if prefixed else 48) + offset, value)
                    with self.assertRaises(ValueError):
                        dna._Binary('graphicids', broken)[2709]

    def test_compact_prefixed_graphic_folder_presence(self):
        def record(flags, nested, folder):
            data = binary('cf147e2b00000000', 136, 3351, {64: nested, 132: flags},
                          {8: 'carthum', 16: 'amarr', 48: 'ab1_t2', 56: folder})
            return data[:8] + bytes(8) + struct.pack('<Q', len(data) - 8) + data[8:]

        path = 'res:/ship/icons'
        for flags, nested, folder in ((0xa58, 1, path), (0xa58, 0, ''), (0x258, 0, '')):
            table = dna._Binary('graphicids', record(flags, nested, folder))
            self.assertEqual(table[3351], ('ab1_t2', 'carthum', 'amarr', folder or None, None))
        for flags, nested, folder in ((0xa58, 0, path), (0xa58, 1, ''), (0x258, 1, path),
                                      (0xa58, 3, path), (0xe58, 1, path), (0x1a58, 1, path)):
            with self.subTest(flags=flags, nested=nested, folder=folder):
                with self.assertRaises(ValueError):
                    dna._Binary('graphicids', record(flags, nested, folder))[3351]

    def test_shared_graphic_signature_requires_one_consistent_layout(self):
        tag = '2279774b6e3bf29b7208d544ab6b1571'
        folder = 'res:/ship/icons'
        old = {24: 'carthum', 32: 'amarr', 64: 'ab1_t2', 72: folder}
        new = {48: folder, 64: 'carthum', 72: 'ab1_t2', 80: 'amarr'}
        for mask, strings, nested in ((0x14b0, old, 80), (0x1720, old, 80), (0x1720, new, 56)):
            with self.subTest(mask=mask, nested=nested):
                data = binary(tag, 152, 3351, {148: mask, nested: 1}, strings)
                self.assertEqual(dna._Binary('graphicids', data)[3351],
                                 ('ab1_t2', 'carthum', 'amarr', folder, None))
                for offset, value in ((nested, 0), (64, 48), (148, mask | 0x2000), (144, 385)):
                    damaged = bytearray(data)
                    struct.pack_into('<I', damaged, 24 + 48 + offset, value)
                    with self.assertRaisesRegex(ValueError, 'graphic layout'):
                        dna._Binary('graphicids', damaged)

        # With only a hull the two earlier mask assignments are indistinguishable.
        sparse = binary(tag, 152, 3351, {148: 0x400}, {24: '', 32: '', 64: 'ab1_t2', 72: ''})
        with self.assertRaisesRegex(ValueError, 'ambiguous'):
            dna._Binary('graphicids', sparse)

        # Both rows are individually valid but require different flag assignments.
        mixed = bytearray(binary(tag, 152, 3351, {148: 0x14b0, 80: 1}, old))
        row = 24 + 48
        mixed[row:row] = mixed[row:row + 152]
        for pos, value in ((24, len(mixed) - 32), (40, 2), (64, 2), (row + 152, 3352)):
            struct.pack_into('<Q', mixed, pos, value)
        for base in (row, row + 152):
            for offset in old:
                pointer = struct.unpack_from('<Q', mixed, base + offset)[0]
                struct.pack_into('<Q', mixed, base + offset, pointer + 152)
        struct.pack_into('<I', mixed, row + 152 + 148, 0x1720)
        with self.assertRaisesRegex(ValueError, 'graphic layout'):
            dna._Binary('graphicids', mixed)

    def test_icon_layouts_validate_path_and_presence_together(self):
        path = 'res:/ui/texture/icons/7_64_15.png'
        for signature, width, offset, mask in (
            ('11f9cf3500000000', 32, 16, 4),
            ('c543957100000000', 48, 32, 16),
            ('e063c32600000000', 48, 32, 16),
            ('e62746ff0dc540cc73e06fca63926f29', 32, 16, 4),
            ('e62746ff0dc540cc73e06fca63926f29', 32, 16, 1),
            ('e62746ff0dc540cc73e06fca63926f29', 32, 8, 1),
        ):
            with self.subTest(signature=signature, offset=offset, mask=mask):
                for flags, value in ((mask, path), (0, path), (mask | 32, path),
                                     (mask, 'description'), (mask, 'res:/../unsafe')):
                    data = binary(signature, width, 0, {width - 4: flags}, {offset: value})
                    if signature[:4] in ('c543', 'e063'):
                        data = data[:8] + bytes(8) + struct.pack('<Q', len(data) - 8) + data[8:]
                    if flags == mask and value == path:
                        self.assertEqual(dna._Binary('iconids', data)[0], path)
                    else:
                        with self.assertRaises(ValueError):
                            dna._Binary('iconids', data)[0]

        ambiguous = binary('e62746ff0dc540cc73e06fca63926f29', 32, 0, {28: 1},
                           {8: path, 16: 'res:/ui/another.png'})
        with self.assertRaisesRegex(ValueError, 'ambiguous'):
            dna._Binary('iconids', ambiguous)

    def test_modern_material_slots_and_zero_icon(self):
        mats = binary('d4be14e0ea29849f11770cb17b9f4166', 168, 36, {160: 0x480},
                      {32: 'silver_true_brushed', 40: '', 48: '', 56: 'silver_true_polished'})
        icon = binary('e62746ff0dc540cc73e06fca63926f29', 32, 0, {28: 1},
                      {8: 'res:/UI/Texture/Icons/7_64_15.png'})
        build = self.build({'types.fsdbinary': types(0), 'graphicids.fsdbinary': graphic(36),
                            'graphicmaterialsets.fsdbinary': mats, 'iconids.fsdbinary': icon})
        result = build.resolve(28659)
        self.assertEqual(result['warnings'], [])
        self.assertEqual(result['iconID'], 0)
        self.assertEqual(result['iconPath'], 'res:/ui/texture/icons/7_64_15.png')
        self.assertEqual(result['dna']['materials'],
                         {'material1': 'silver_true_brushed', 'material4': 'silver_true_polished'})

    def test_2022_types_and_explicit_static_icon_only(self):
        table = binary('f651bbb97a66ee8c97305572880850df', 136, 34, {80: 22, 112: 34, 132: 0x40})
        build = self.build({'types.fsdbinary': table,
                            'iconids.static': static(22, {0: 'res:/ui/icon.png', 2: 'png'})})
        self.assertEqual(build.resolve(34), dict(present=True, graphicID=None, iconID=22, dna=None,
                                                 iconPath='res:/ui/icon.png', warnings=[]))
        self.assertNotIn('graphicids.fsdbinary', self.calls)

    def test_same_material_tag_with_and_without_length_prefix(self):
        raw = binary('6dacb7ba00000000', 168, 36, {160: 0x480},
                     {48: 'silver_true_brushed', 72: 'silver_true_polished'})
        prefixed = raw[:8] + bytes.fromhex('bf0d957aa846b730') + struct.pack('<Q', len(raw) - 8) + raw[8:]
        for data in (raw, prefixed):
            self.assertEqual(dna._Binary('graphicmaterialsets', data)[36],
                             dict(material1='silver_true_brushed', material4='silver_true_polished'))
        for data in (prefixed[:-1], prefixed + b'\0', prefixed[:23],
                     prefixed[:24] + bytes(8) + prefixed[32:],
                     raw[:8] + bytes(8) + raw[16:]):
            with self.assertRaises(ValueError):
                dna._Binary('graphicmaterialsets', data)

    def test_default_pattern_survives_both_material_layouts(self):
        for signature, flags, strings in (
            ('6dacb7ba00000000', 0x34, {16: 'stripes', 24: 'navy', 32: 'silver'}),
            ('d4be14e0ea29849f11770cb17b9f4166', 0x3010, {8: 'silver', 72: 'navy', 80: 'stripes'}),
        ):
            with self.subTest(signature=signature):
                mats = binary(signature, 168, 385, {160: flags}, strings)
                build = self.build({'types.fsdbinary': types(), 'graphicids.fsdbinary': graphic(385),
                                    'graphicmaterialsets.fsdbinary': mats})
                result = build.resolve(28659)
                self.assertEqual(result['warnings'], [])
                self.assertEqual(result['dna']['materials'], dict(sofPatternName='stripes',
                                 sofFactionName='navy', custommaterial1='silver'))
                self.assertFalse(any('skin' in name for name in self.calls))

    def test_unresolved_default_pattern_warns_even_with_valid_mesh_slot(self):
        for pattern in ({}, {80: '../invalid'}, {80: ''}):
            mats = binary('d4be14e0ea29849f11770cb17b9f4166', 168, 385, {160: 0x2080},
                          {32: 'steel', **pattern})
            build = self.build({'types.fsdbinary': types(), 'graphicids.fsdbinary': graphic(385),
                                'graphicmaterialsets.fsdbinary': mats})
            result = build.resolve(28659)
            self.assertEqual(result['dna']['materialSetID'], 385)
            self.assertTrue(any('sofPatternName' in w for w in result['warnings']))
            self.assertNotIn('materials', result['dna'])

    def test_graphic_lookup_does_not_claim_type_association(self):
        build = self.build({'graphicids.fsdbinary': graphic()})
        self.assertIsNone(build.resolve(3351)['dna'])
        self.assertIsNone(build.resolve(28659)['dna'])
        result = build.resolve_graphic(3351)
        self.assertEqual(result['graphicID'], 3351)
        self.assertIn('unverified', result['warnings'][0])
        self.assertIsNone(build.resolve_graphic(28659)['graphicID'])
        self.assertEqual(self.calls.count('evetypes.static'), 1)

    def test_corrupt_or_unknown_format_never_uses_another_table(self):
        for data in (b'unknown', graphic()[:-1], graphic()[:24] + bytes(8) + graphic()[32:]):
            build = self.build({'types.fsdbinary': types(), 'graphicids.fsdbinary': data})
            result = build.resolve(28659)
            self.assertEqual(result['graphicID'], 3351)
            self.assertIsNone(result['dna'])
            self.assertIsNone(result['iconPath'])
            self.assertTrue(result['warnings'])
            self.assertNotIn('graphicids.static', self.calls)
        bad = static(3351, {2: 'amarr'}, b'unknown serialized object')
        build = self.build({'graphicids.static': bad})
        self.assertIn('unsupported static schema', build.resolve_graphic(3351)['warnings'][-1])

    def test_untrusted_sqlite_and_json(self):
        for data in (b'SQLite format 3\0' + bytes(100),
                     sqlite_types(ddl='CREATE VIEW cache AS SELECT 1 AS key, 2 AS value'),
                     sqlite_types(ddl='CREATE TABLE cache(key, value AS (key + 1))'),
                     sqlite_types('{"typeID":1,"graphicID":3351}'),
                     sqlite_types('{"typeID":28659,"graphicID":false}'),
                     sqlite_types('{"typeID":28659,"graphicID":1,"graphicID":3351}')):
            result = self.build({'evetypes.static': data}).resolve(28659)
            self.assertIsNone(result['graphicID'])
            self.assertIn('evetypes.static', result['warnings'][0])

    def test_missing_explicit_icon_does_not_substitute_graphic_icon(self):
        build = self.build({'types.fsdbinary': types(33), 'graphicids.fsdbinary': graphic()})
        result = build.resolve(28659)
        self.assertIsNone(result['iconPath'])
        self.assertEqual(result['dna']['hull'], 'ab1_t2')
        self.assertIn('iconids', result['warnings'][0])

    def test_incomplete_dna_and_unsafe_paths(self):
        for folder in ('res:/../other', 'file:/private', 'res://host', 'res:/bad%20path'):
            build = self.build({'types.fsdbinary': types(),
                                'graphicids.fsdbinary': graphic(race='', folder=folder)})
            result = build.resolve(28659)
            self.assertIsNone(result['dna'])
            self.assertIsNone(result['iconPath'])
            self.assertEqual(len(result['warnings']), 2)

    def test_presence_requires_a_valid_type_lookup(self):
        for name, table in [('types.fsdbinary', types()), ('evetypes.static', sqlite_types())]:
            build = self.build({name: table})
            self.assertIs(build.resolve(28659)['present'], True)
            self.assertIs(build.resolve(100)['present'], False)
            self.assertIsNone(self.build({name: b'broken'}).resolve(100)['present'])
        self.assertIsNone(self.build({}).resolve(100)['present'])
        empty = self.build({'evetypes.static': sqlite_types('{"typeID":28659}')})
        self.assertIs(empty.resolve(28659)['present'], True)

    def test_shared_tables_by_content_and_secondary_failure(self):
        shared = {}
        data = sqlite_types()
        calls = []

        def read(name):
            if name == 'types.fsdbinary':
                raise FileNotFoundError(name)
            if name == 'evetypes.static':
                return data
            calls.append(name)
            raise TimeoutError(name)

        with patch.object(dna, '_types_sqlite', wraps=dna._types_sqlite) as parse:
            for _ in range(2):
                build = dna.HistoricalGraphics(read, shared_tables=shared)
                for _ in range(2):
                    result = build.resolve(28659)
                    self.assertIs(result['present'], True)
                    self.assertIn('TimeoutError', result['warnings'][0])
            parse.assert_called_once()
        self.assertEqual(calls, ['graphicids.fsdbinary'] * 2)

    def test_access_errors_propagate_without_retry(self):
        def denied(name):
            raise PermissionError(name)

        with self.assertRaisesRegex(PermissionError, 'types.fsdbinary'):
            dna.HistoricalGraphics(denied).resolve(28659)


@unittest.skipUnless(os.environ.get('EVE_HISTORY_ASSETS_CACHE'), 'requires the offline Paladin build cache')
class TestPaladinBuilds(unittest.TestCase):
    def test_cached_icon_schemas_and_reordered_pointers(self):
        from history_assets import _Build, _Cache

        cache = _Cache(Path(os.environ['EVE_HISTORY_ASSETS_CACHE']), True)
        for number, count in (
            (1381452, 2572), (1396960, 2572), (1457944, 2633), (1459933, 2633),
            (1468687, 2633), (1482909, 2640), (1510825, 2656), (1547102, 2689),
            (1872365, 2986), (1873232, 2986), (1898205, 3063), (1899691, 3093),
            (3682781, 4908),
        ):
            with self.subTest(build=number):
                client = _Build(number, cache)
                table = dna._Binary('iconids', client.read_app('iconids.fsdbinary'))
                paths = {key: table[key] for key in table.rows}
                self.assertEqual(len(paths), count)
                self.assertEqual(paths[0], 'res:/ui/texture/icons/7_64_15.png')
                self.assertEqual(paths[22], 'res:/ui/texture/icons/6_64_14.png')
                if number == 1381452:
                    parallel = dna._Static('iconids', client.read_app('iconids.static'))
                    self.assertEqual(paths, {key: parallel[key] for key in parallel.rows})

    def test_cached_material_header_transition(self):
        from history_assets import _Build, _Cache

        cache = _Cache(Path(os.environ['EVE_HISTORY_ASSETS_CACHE']), True)
        for number, count in ((1451894, 322), (1457944, 326), (1459933, 326), (1462795, 326),
                              (1468687, 326), (1470987, 330), (1482909, 330), (1510825, 340),
                              (1514398, 347), (1547102, 347)):
            with self.subTest(build=number):
                client = _Build(number, cache)
                data = client.read_app('graphicmaterialsets.fsdbinary')
                self.assertEqual(data[:8].hex(), '6dacb7ba00000000')
                if number == 1451894:
                    self.assertEqual(struct.unpack_from('<Q', data, 8), (24,))
                else:
                    self.assertEqual(struct.unpack_from('<QQ', data, 16), (len(data) - 24, 24))
                table = dna._Binary('graphicmaterialsets', data)
                materials = {key: table[key] for key in table.rows}
                self.assertEqual(len(materials), count)
                self.assertEqual(materials[385]['sofPatternName'], 'kaalakiota_caldari')
                self.assertEqual(materials[36], dict(material1='silver_true_brushed',
                                                     material4='silver_true_polished'))
                graphics = dna._Binary('graphicids', client.read_app('graphicids.fsdbinary'))
                referenced = {graphics[key][-1] for key in graphics.rows} - {None}
                self.assertEqual(len(referenced), 32 if number == 1451894 else 33)
                self.assertTrue(referenced <= materials.keys())

    def test_cached_material_layout_boundaries(self):
        from history_assets import _Build, _Cache

        cache = _Cache(Path(os.environ['EVE_HISTORY_ASSETS_CACHE']), True)

        def materials(number):
            data = _Build(number, cache).read_app('graphicmaterialsets.fsdbinary')
            table = dna._Binary('graphicmaterialsets', data)
            return {key: table[key] for key in table.rows}

        early = materials(1842315)
        for key in (2649, 2655):
            self.assertNotIn('sofFactionName', early[key])
            self.assertTrue(early[key]['sofPatternName'])
        for before, after, count in ((1872365, 1873232, 523), (1898205, 1899691, 555)):
            with self.subTest(before=before, after=after):
                left, right = materials(before), materials(after)
                self.assertEqual(len(left), count)
                self.assertEqual(left, {key: right[key] for key in left})
                self.assertEqual(left[36], dict(material1='silver_true_brushed',
                                                material4='silver_true_polished'))
                self.assertEqual(left[385]['sofFactionName'], 'kaalakiota')

    def test_transitional_graphics_from_verified_build_indices(self):
        from history_assets import _Build, _Cache

        cache = _Cache(Path(os.environ['EVE_HISTORY_ASSETS_CACHE']), True)
        # Distinct graphicids blobs observed in the failed fleet comparisons.
        for build, signature, count, materials, faction in (
            (1369006, '1f2a8f5500000000', 3619, 37, 'sarum'),
            (1379501, '1f2a8f5500000000', 3619, 37, 'sarum'),
            (1396960, '6e16e29b00000000', 3624, 39, 'sarum'),
            (1457944, 'bb4e2f2e00000000', 3728, 44, 'carthum'),
            (1482909, 'bb4e2f2e00000000', 3743, 44, 'carthum'),
            (1510825, 'bb4e2f2e00000000', 3754, 44, 'carthum'),
            (1547102, 'bb4e2f2e00000000', 3810, 44, 'carthum'),
            (1604553, 'cf147e2b00000000', 3844, 44, 'carthum'),
            (1612826, 'cf147e2b00000000', 3844, 44, 'carthum'),
            (1622724, 'cf147e2b00000000', 3844, 44, 'carthum'),
            (1645304, 'cf147e2b00000000', 3848, 44, 'carthum'),
            (1659284, 'cf147e2b00000000', 3849, 44, 'carthum'),
            (1704507, 'cf147e2b00000000', 3853, 44, 'carthum'),
            (1744628, 'cf147e2b00000000', 3882, 49, 'carthum'),
            (1872365, '2279774b6e3bf29b7208d544ab6b1571', 4095, 48, 'carthum'),
            (1873232, '2279774b6e3bf29b7208d544ab6b1571', 4095, 48, 'carthum'),
            (1880725, '2279774b6e3bf29b7208d544ab6b1571', 4095, 48, 'carthum'),
            (1883449, '2279774b6e3bf29b7208d544ab6b1571', 4133, 48, 'carthum'),
            (1892398, '2279774b6e3bf29b7208d544ab6b1571', 4133, 48, 'carthum'),
            (1893597, '2279774b6e3bf29b7208d544ab6b1571', 4134, 48, 'carthum'),
            (1898205, '2279774b6e3bf29b7208d544ab6b1571', 4134, 48, 'carthum'),
            (1899691, '2279774b6e3bf29b7208d544ab6b1571', 4164, 49, 'carthum'),
        ):
            with self.subTest(build=build):
                client = _Build(build, cache)
                data = client.read_app('graphicids.fsdbinary')
                self.assertEqual(data[:len(signature) // 2].hex(), signature)
                table = dna._Binary('graphicids', data)
                self.assertEqual(len(table.rows), count)
                self.assertEqual(sum(table[k][-1] is not None for k in table.rows), materials)
                self.assertEqual(table[2709], ('ci1_t2', 'kaalakiota', 'caldari',
                                 'res:/dx9/model/ship/caldari/industrial/ci1/icons', 385))
                result = dna.HistoricalGraphics(client.read_app).resolve(28659)
                self.assertEqual(result['warnings'], [])
                self.assertEqual(result['graphicID'], 3351)
                self.assertEqual(result['dna'], dict(hull='ab1_t2', faction=faction,
                                                     race='amarr', materialSetID=None))
                self.assertIn(result['iconPath'], client.rows)

    def test_four_icon_changes_without_graphic_hints(self):
        from history_assets import _Build, _Cache

        cache = _Cache(Path(os.environ['EVE_HISTORY_ASSETS_CACHE']), True)
        # MD5 values are from the build indices. No image bytes are needed.
        digests = (
            'b47c2d4119cb678b286a24a17fda1e55',
            '6e156965b299300f174d8fdd7fdd9d76',
            'df8577aa0c9bdfd2f61917bd280bab9e',
            '24c1a9408763470cc09278bad3e01c7d',
            '3c53e15da94f030332891c65998423f7',
        )
        pairs = ((1140953, 1142279), (1226572, 1228281), (1271564, 1275090), (1431049, 1434771))
        for i, pair in enumerate(pairs):
            for build, expected in zip(pair, digests[i:i + 2]):
                with self.subTest(build=build):
                    client = _Build(build, cache)
                    result = dna.HistoricalGraphics(client.read_app).resolve(28659)
                    self.assertEqual(result['warnings'], [])
                    self.assertEqual(result['graphicID'], 3351)
                    self.assertIsNone(result['iconID'])
                    self.assertEqual(result['dna'], dict(hull='ab1_t2', race='amarr',
                                                         faction='carthum' if i == 3 else 'sarum',
                                                         materialSetID=None))
                    self.assertEqual(client.rows[result['iconPath']].digest, expected)


if __name__ == '__main__':
    unittest.main()
