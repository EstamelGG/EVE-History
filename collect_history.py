"""Compare all current ships at each ship icon patch in a generated site or offline copy."""
import argparse
from collections import Counter, defaultdict
import gzip
from hashlib import sha256
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
import zlib


KEY = re.compile(r'[0-9a-f]{2}/[0-9a-f]{16}_[0-9a-f]{32}')
GRAPHIC = re.compile(r'(?:^|/)(\d+)_64(_bp)?\.png$')
RETRYABLE = {'partial', 'unavailable'}


def replace(path, data):
    stream = NamedTemporaryFile(dir=path.parent, delete=False)
    tmp = Path(stream.name)
    try:
        with stream:
            stream.write(data)
        if path.suffix == '.js':
            tmp.chmod(0o644)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def write_script(path, name, payload):
    text = json.dumps(payload, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
    replace(path, f'{name}={text};\n'.encode())


def read_script(path, name):
    prefix, sep, text = path.read_text(encoding='utf-8-sig').partition('=')
    if not sep or prefix.strip() != name:
        raise ValueError(f'Unexpected data assignment in {path}')
    return json.loads(text.strip().removesuffix(';'))


def id_changes(events, field):
    def number(value):
        return int(value) if str(value).isdigit() else None

    return [(i, number(old), number(new)) for i, _, name, old, new, _ in events
            if name.lower() == field.lower()]


def historic_id(current, edits, index):
    """Hints only. Prefer adjacent historical edits to the current SDE."""
    for i, old, new in edits:
        if index < i:
            return old, old
        if index == i:
            return old, new
        current = new
    return current, current


def icon_candidates(detail, resources, blueprint, legacy=False, *, fleet=False):
    _, fields, _, events, links = detail[:5]
    graphics = id_changes(events, 'graphicID')
    switches = set()
    if fleet and not blueprint:
        listed = {i for i, _, field, _, new, _ in events if field == '收录状态' and new == '已收录'}
        switches = {(i, new) for i, old, new in graphics
                    if old and new and old != new and i not in listed}
    found = {}

    def candidate(index):
        _, graphic = historic_id(fields.get('graphicID'), graphics, index)
        return found.setdefault(index, dict(graphicID=graphic, path='', old='', new='', iconIDChange=False))

    for i, _, field, old, new, _ in events:
        # An empty old value is an initial listing. Literal "None" is a recorded value.
        if field.lower() == 'iconid' and old and new and old != new:
            candidate(i)['iconIDChange'] = True
    for ref in links:
        path, entries = resources[ref[0]]
        path = path.lower().removeprefix('res:/')
        if not path.endswith('.png'):
            continue
        # New exports have already resolved explicit iconIDs and blueprint paths.
        # Only legacy links lack that filtering. Numeric filenames alone are ambiguous.
        match = GRAPHIC.search(path)
        if legacy:
            if not match or bool(match[2]) != blueprint:
                continue
        for pos in ref[1] if len(ref) > 1 else range(len(entries)):
            i, old, new, _ = entries[pos]
            if not new or not KEY.fullmatch(new) or (old and not KEY.fullmatch(old)):
                continue
            # A new path can have no old key. Join the two observations by
            # patch and destination graphic, never by their independent CIDs.
            switched = switches and match and not match[2] and (i, int(match[1])) in switches
            if not switched and (not old or old[-32:] == new[-32:]):
                continue
            if legacy and int(match[1]) not in historic_id(fields.get('graphicID'), graphics, i):
                continue
            row = candidate(i)
            # One comparison per type/patch. Keep all observations in detail[4].
            if not row['path']:
                row.update(path='res:/' + path, old=old, new=new)
    return found


def discover(parts, items, resources, *, type_id=None, legacy=False, fleet=True):
    """Select patches over the whole current ship roster before narrowing output."""
    triggers = set()
    pairs = defaultdict(dict)
    for shard in parts.values():
        for tid, detail in shard.items():
            if not fleet and type_id is not None and type_id != tid:
                continue
            item = items[tid]
            candidates = icon_candidates(detail, resources, item[3] == 9, legacy, fleet=fleet and item[3] == 6)
            item[7] = int(bool(candidates))
            if fleet:
                if item[3] == 6:
                    triggers.update(candidates)
            else:
                for i, candidate in candidates.items():
                    pairs[i][tid] = candidate
    if fleet:
        # No SDE graphic or icon hints. Both sides must resolve their own tables.
        roster = {tid: {} for tid, item in items.items()
                  if item[3] == 6 and (type_id is None or type_id == tid)}
        return dict.fromkeys(sorted(triggers), roster) if roster else {}
    return pairs


def valid(report, before, after, fleet=False):
    return (isinstance(report, dict) and report.get('status') in ('ok', 'partial', 'unavailable', 'not_applicable')
            and report.get('fleet', False) is fleet
            and isinstance(report.get('files'), list) and isinstance(report.get('warnings'), list)
            and all(isinstance(message, str) for message in report['warnings'])
            and not missing_module(report)
            and all(isinstance(report.get(side), dict) and report[side].get('build') == build
                    and isinstance(report[side].get('verified'), bool)
                    and (not fleet or ('present' in report[side] and
                         type(report[side]['present']) in (bool, type(None))))
                    for side, build in [('before', before), ('after', after)]))


def prefer_saved(existing, incoming):
    """Keep a complete result or earlier partial evidence if a retry regresses."""
    return existing and ((existing['status'] not in RETRYABLE and incoming['status'] in RETRYABLE) or
                         (existing['status'] == 'partial' and incoming['status'] == 'unavailable'))


def missing_module(report):
    return any('ModuleNotFoundError:' in msg or 'ImportError:' in msg for msg in report.get('warnings', []))


def run_engine(before, after, batch, cache, offline):
    # The engine can surface optional parser import errors as per-side diagnostics.
    # Fail fast on incomplete installs instead of checkpointing them as historical gaps.
    from historical_dna import HistoricalGraphics
    from sof_black import collect_sof
    from history_assets import collect_pair
    if not all(callable(f) for f in (HistoricalGraphics.resolve, HistoricalGraphics.resolve_graphic, collect_sof)):
        raise ImportError('Incomplete historical asset parsers')
    return collect_pair(before, after, batch, cache, offline=offline)


def engine_batches(before, after, batch, cache, offline, fleet, batch_size):
    if fleet:
        from history_assets import iter_fleet
        yield from iter_fleet(before, after, batch, cache, offline=offline, batch_size=batch_size)
    else:
        try:
            results = run_engine(before, after, batch, cache, offline)
        except (OSError, ValueError, EOFError, zlib.error) as error:
            print(f'Patch {before} -> {after} failed: {error}', flush=True)
            results = {}
        yield {tid: results.get(tid) for tid in batch}


def unavailable(before, after, warning):
    def side(build):
        return dict(build=build, graphicID=None, icon=None, dna=None, materialSetID=None, verified=False)
    return dict(status='unavailable', before=side(before), after=side(after), files=[], warnings=[warning])


def _same_json(left, right):
    # Unlike Python equality this distinguishes false, 0 and 0.0.
    return json.dumps(left, sort_keys=True, allow_nan=False) == json.dumps(right, sort_keys=True, allow_nan=False)


def _check_side(build, row):
    """Accept only an engine self-comparison, never a projected gap or pair."""
    if (not valid(row, build, build, True) or not publishable(row)
            or set(row) != {'before', 'after', 'fleet', 'status', 'files', 'warnings'}
            or not _same_json(row['before'], row['after'])):
        raise ValueError(f'Invalid self-comparison for build {build}')
    side = row['before']
    if (type(side['build']) is not int or side['present'] is None
            or (row['status'] == 'ok' and row['warnings'])
            or (not side['present'] and (row['status'] != 'not_applicable' or side['verified']
                or any(v is not None for k, v in side.items() if k not in ('build', 'verified', 'present'))))
            or (row['status'] == 'not_applicable' and (row['files'] or side.get('dna')))):
        raise ValueError(f'Invalid ship presence for build {build}')
    for warning in row['warnings']:
        if warning.startswith('Build ') and not warning.startswith(f'Build {build}: '):
            raise ValueError(f'Wrong diagnostic source for build {build}')
    paths = set()
    for file in row['files']:
        if not isinstance(file, list) or len(file) != 6:
            raise ValueError(f'Invalid self-comparison file for build {build}')
        path, old, new, left, right, source = file
        if (not isinstance(path, str) or not path.startswith('res:/') or path in paths
                or any(part in ('', '.', '..') for part in path[5:].split('/'))
                or not isinstance(source, str) or not source.strip()
                or old != new or left != right or type(left) is not type(right)
                or (old is None and (left is not None or row['status'] != 'partial'))
                or (old is not None and (not isinstance(old, str) or not KEY.fullmatch(old)
                                         or type(left) is not int or left < 0))):
            raise ValueError(f'Invalid file evidence for build {build}: {path}')
        paths.add(path)


def _available_side(patch, builds):
    return next(((name, build) for name, build in zip(('before', 'after'), patch[1:3])
                 if build not in builds), None)


def protected_gap(patch, builds, comparison=None):
    """Keep independently observed evidence without inferring a change."""
    if not builds or any(type(b) is not int or b <= 0 or b not in patch[1:3] for b in builds):
        raise ValueError(f'Invalid protected builds {builds} for {patch}')
    numbers = sorted(set(builds))
    warning = f"官方二进制索引受保护（Build {', '.join(map(str, numbers))}），无法核实两侧历史资料。"
    report = unavailable(patch[1], patch[2], warning)
    report.update(fleet=True, protectedBuilds=numbers)
    for side in ('before', 'after'):
        report[side]['present'] = None
    if comparison is not None:
        available = _available_side(patch, numbers)
        if not available:
            raise ValueError('No unprotected side')
        name, build = available
        _check_side(build, comparison)
        report[name] = comparison[name].copy()
        report['sideStatus'] = comparison['status']
        report['warnings'] = [
            f"官方二进制索引受保护（Build {numbers[0]}），仅有 Build {build} 的同版自比资料，不能判断新增或移除。",
            *comparison['warnings']]
        for path, key, _, size, _, source in comparison['files']:
            values = [key, None, size, None] if name == 'before' else [None, key, None, size]
            report['files'].append([path, *values, source])
    return report


def check_gap(patch, report):
    builds = report['protectedBuilds']
    if not isinstance(builds, list):
        raise ValueError(f'Invalid protectedBuilds for {patch}')
    expected = protected_gap(patch, builds)
    if 'sideStatus' in report:
        available = _available_side(patch, builds)
        if not available or not valid(report, patch[1], patch[2], True):
            raise ValueError(f'Invalid protected side for {patch}')
        name, _ = available
        # Recreate the self-comparison from the observed columns only. Exact
        # projection below rejects any data smuggled into the protected side.
        pos = 1 if name == 'before' else 2
        files = []
        for file in report['files']:
            if not isinstance(file, list) or len(file) != 6:
                raise ValueError(f'Invalid protected file for {patch}')
            key, size = file[pos], file[pos + 2]
            files.append([file[0], key, key, size, size, file[5]])
        comparison = dict(fleet=True, before=report[name], after=report[name], files=files,
                          status=report['sideStatus'], warnings=report['warnings'][1:])
        expected = protected_gap(patch, builds, comparison)
    if not _same_json(report, expected):
        raise ValueError(f'Invalid protected gap for {patch}')
    return builds


def checkpoint_path(directory, patch):
    # Ordinals can change when Hobo pages are re-merged. Preserve the CLI's
    # original JSON encoding and digest so an in-flight collection can resume.
    digest = sha256(json.dumps(patch).encode()).hexdigest()[:16]
    return directory / f'{patch[1]}-{patch[2]}-{digest}.json.gz'


def cached_report(record, hint, patch, fleet):
    if (isinstance(record, list) and len(record) == 2 and record[0] == hint
            and valid(record[1], patch[1], patch[2], fleet)):
        return record[1]


def publishable(report):
    return report['status'] != 'unavailable' and (
        report['status'] != 'partial' or any(w.strip() for w in report['warnings']))


def check_fleet(patch, reports, roster, *, allow_protected=False):
    counts = Counter(pending=0, unavailable=0, partial=0, invalid=0, undiagnosed=0)
    protected = None
    for tid in roster:
        report = reports.get(tid)
        if report is None:
            counts['pending'] += 1
        elif not valid(report, patch[1], patch[2], True):
            counts['invalid'] += 1
        elif 'protectedBuilds' in report:
            builds = check_gap(patch, report)
            if not allow_protected or (protected is not None and protected != builds):
                raise ValueError(f'Unexpected protected gap for {patch}')
            protected = builds
            counts['protected'] += 1
            if 'sideStatus' in report:
                counts['withSide'] += 1
                if report['sideStatus'] == 'partial':
                    counts['sidePartial'] += 1
        elif 'sideStatus' in report:
            counts['invalid'] += 1
        else:
            counts[report['status']] += 1
            if report['status'] == 'partial' and not publishable(report):
                counts['undiagnosed'] += 1
    counts['unexpected'] = len(reports.keys() - roster.keys())
    if not roster or any(counts[k] for k in ('pending', 'invalid', 'unavailable', 'undiagnosed', 'unexpected')):
        raise ValueError(f'Incomplete fleet for {patch}: {dict(counts)}')
    return counts


def patch_indices(patches):
    indices = {tuple(p): i for i, p in enumerate(patches)}
    if not indices or len(indices) != len(patches):
        raise ValueError('Empty timeline or duplicate patch identity')
    return indices


def read_checkpoint(target, *, strict=False):
    try:
        records = json.loads(gzip.decompress(target.read_bytes()))
        if strict and not isinstance(records, dict):
            raise ValueError(f'Invalid checkpoint: {target}')
        return records if isinstance(records, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, EOFError, ValueError, zlib.error) as exc:
        if strict:
            raise ValueError(f'Cannot read checkpoint: {target}') from exc
        return {}


def _unique_fields(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('Duplicate JSON key in side cache')
    return result


def _side_cache(cache, build, roster):
    target = cache / 'reports/sides' / f'{build}.json.gz'
    try:
        rows = json.loads(gzip.decompress(target.read_bytes()), object_pairs_hook=_unique_fields)
    except FileNotFoundError:
        return None
    except (OSError, EOFError, ValueError, zlib.error) as exc:
        raise ValueError(f'Cannot read side cache: {target}') from exc
    if not isinstance(rows, dict) or rows.keys() != {str(tid) for tid in roster}:
        raise ValueError(f'Side cache roster mismatch for build {build}')
    for tid, row in rows.items():
        try:
            _check_side(build, row)
        except ValueError as exc:
            raise ValueError(f'{target}, type {tid}: {exc}') from exc
    return rows


def load_fleet(cache, patch, roster, protected=()):
    """Only absent entries can become gaps. Never hide a failed or corrupt record."""
    target = checkpoint_path(cache / 'reports/fleet', patch)
    records = read_checkpoint(target, strict=bool(protected))
    available = _available_side(patch, protected) if protected else None
    sides = None
    if available and any(str(tid) not in records for tid in roster):
        sides = _side_cache(cache, available[1], roster)
    reports = {}
    for tid, hint in roster.items():
        key = str(tid)
        if protected and key not in records:
            reports[tid] = protected_gap(patch, protected, sides[key] if sides is not None else None)
        else:
            report = cached_report(records.get(key), hint, patch, True)
            if report and 'protectedBuilds' in report:
                raise ValueError(f'Unexpected protected marker in checkpoint for {patch}, type {tid}')
            reports[tid] = report
    return reports, check_fleet(patch, reports, roster, allow_protected=bool(protected))


def save_checkpoint(target, updates):
    if updates:
        records = read_checkpoint(target) | updates
        payload = json.dumps(records, separators=(',', ':'), allow_nan=False).encode()
        replace(target, gzip.compress(payload, compresslevel=3))
        updates.clear()


def collect(patches, parts, pairs, cache, *, fleet=True, offline=False, max_pairs=1, max_types=128, batch_size=16,
            retry_failed=False, refresh=False, dirty=None, for_archive=False):
    """Resume newest first. Only new engine calls count against either budget."""
    if max_pairs < 0 or max_types < 0:
        raise ValueError('Budgets must be non-negative')
    if batch_size < 1:
        raise ValueError('Batch size must be positive')
    stats = Counter(pending=0)
    directory = cache / 'reports'
    if fleet:
        directory /= 'fleet'
    directory.mkdir(parents=True, exist_ok=True)
    for index in sorted(pairs, reverse=True):
        patch = patches[index]
        before, after = patch[1:3]
        target = checkpoint_path(directory, patch)
        records = read_checkpoint(target)
        batch = {}
        reports = {}
        updates = {}
        for tid, hint in sorted(pairs[index].items()):
            detail = parts[tid // 500][tid]
            record = records.get(str(tid))
            report = detail[5].get(str(index)) if len(detail) > 5 else None
            if not valid(report, before, after, fleet):
                report = None
            saved = cached_report(record, hint, patch, fleet)
            if saved and not prefer_saved(report, saved):
                report = saved
            if for_archive and report and not publishable(report):
                report = None
            if report and record != [hint, report]:
                updates[str(tid)] = [hint, report]
            if report:
                reports[tid] = report
            if report and not refresh and not (retry_failed and report['status'] in RETRYABLE):
                stats['reused'] += 1
            elif stats['pairs'] < max_pairs and stats['attempted'] + len(batch) < max_types:
                batch[tid] = hint
            elif not report:
                stats['pending'] += 1
            else:
                stats['deferred'] += 1

        if batch:
            print(f'Patch {index}: {before} -> {after}, {len(batch)} types', flush=True)
            stats.update(pairs=1, attempted=len(batch))
            remaining = set(batch)
            for results in engine_batches(before, after, batch, cache, offline, fleet, batch_size):
                if not results or not remaining.issuperset(results):
                    raise ValueError(f'Unexpected comparison batch for patch {index}')
                for tid, result in results.items():
                    if result and missing_module(result):
                        raise ImportError('Missing historical asset parser. Batch not checkpointed.')
                    if not valid(result, before, after, fleet) or 'protectedBuilds' in result:
                        if fleet:
                            raise ValueError(f'Invalid fleet report for patch {index} type {tid}')
                        result = unavailable(before, after, 'No valid report returned for this comparison.')
                    if prefer_saved(reports.get(tid), result):
                        stats['retained'] += 1
                        continue
                    updates[str(tid)] = [batch[tid], result]
                    reports[tid] = result
                save_checkpoint(target, updates)
                remaining.difference_update(results)
            if remaining:
                raise ValueError(f'Incomplete comparison for patch {index}: {len(remaining)} missing')
        save_checkpoint(target, updates)
        for tid, report in reports.items():
            stats[report['status']] += 1
            detail = parts[tid // 500][tid]
            if len(detail) == 5:
                detail.append({})
            if detail[5].get(str(index)) != report:
                detail[5][str(index)] = report
                if dirty is not None:
                    dirty.add(tid // 500)
    print('Asset comparisons:', dict(stats), flush=True)
    return dict(stats)


def strip_legacy(catalog, parts, items):
    """Keep only matching graphic icon observations available in an old site."""
    resources = catalog['resources']
    remap, retained = {}, []
    for shard in parts.values():
        for tid, detail in shard.items():
            edits = id_changes(detail[3], 'graphicID')
            links = []
            for ref in detail[4]:
                path, entries = resources[ref[0]]
                match = GRAPHIC.search(path)
                if not match or bool(match[2]) != (items[tid][3] == 9):
                    continue
                visible = [p for p in (ref[1] if len(ref) > 1 else range(len(entries)))
                           if int(match[1]) in historic_id(detail[1].get('graphicID'), edits, entries[p][0])]
                if not visible:
                    continue
                if ref[0] not in remap:
                    remap[ref[0]] = len(retained)
                    retained.append(resources[ref[0]])
                link = [remap[ref[0]]]
                if len(visible) != len(entries):
                    link.append(visible)
                links.append(link)
            detail[4] = links
    catalog.update(resources=retained, pathBuild=None)
    print(f'Legacy conversion: retained {len(retained)} of {len(resources)} paths')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--site', type=Path, required=True, help='Generated site copy to update in place')
    parser.add_argument('--cache', type=Path, default=Path(__file__).resolve().parent / '.cache/assets',
                        help='Engine cache root. Reports are checkpointed in its reports/ subdirectory.')
    parser.add_argument('--icons-only', action='store_true',
                        help='Legacy mode: compare only items whose own icon changed, including non-ships')
    parser.add_argument('--type-id', type=int, help='Restrict output, keeping all ship triggers in fleet mode')
    parser.add_argument('--batch-size', type=int, default=16, help='Ships per atomic checkpoint (default 16)')
    parser.add_argument('--patch', type=int, help='Zero-based Hoboleaks patch index')
    parser.add_argument('--after', type=int, help='All matching after builds, still grouped by patch index')
    parser.add_argument('--max-pairs', type=int, default=1, help='New comparisons (default 1, 0 = reuse only)')
    parser.add_argument('--max-types', type=int, default=128, help='Total type comparisons (default 128)')
    parser.add_argument('--all', action='store_true', help='Remove both budgets for the selected backfill')
    parser.add_argument('--retry-failed', action='store_true', help='Retry partial and unavailable reports')
    parser.add_argument('--refresh', action='store_true',
                        help='Recompute selected reports within budget, preserving complete results on failure')
    parser.add_argument('--offline', action='store_true', help='Use only local engine inputs')
    parser.add_argument('--strip-legacy', action='store_true', help='Convert old site copy, rewriting all shards')
    parser.add_argument('--dry-run', action='store_true', help='List candidate counts without writes or downloads')
    args = parser.parse_args()
    data = args.site / 'data'
    catalog = read_script(data / 'catalog.js', 'window.archive')
    patches = catalog['patches']
    items = {item[0]: item for item in catalog['items']}
    if args.type_id is not None and args.type_id not in items:
        parser.error('Unknown type ID')
    if args.patch is not None and not 0 <= args.patch < len(patches):
        parser.error('Unknown patch index')
    if min(args.max_pairs, args.max_types) < 0:
        parser.error('Budgets must be non-negative')
    fleet = not args.icons_only
    if fleet and args.type_id is not None and items[args.type_id][3] != 6:
        parser.error('Expected a current ship type ID. Use --icons-only for other items.')
    if args.batch_size < 1:
        parser.error('Batch size must be positive')
    legacy = catalog.get('pathBuild') is not None
    convert = args.strip_legacy and legacy
    parts = {}
    for part in sorted({tid // 500 for tid in items if convert or not fleet or items[tid][3] == 6}):
        if not convert and not fleet and args.type_id is not None and part != args.type_id // 500:
            continue
        rows = read_script(data / f'{part}.js', f'window.parts[{part}]')
        parts[part] = {int(tid): detail for tid, detail in rows.items()}
    if convert:
        strip_legacy(catalog, parts, items)
    pairs = discover(parts, items, catalog['resources'], type_id=None if convert else args.type_id,
                     legacy=legacy and not convert, fleet=fleet)
    pairs = {i: ({args.type_id: batch[args.type_id]} if args.type_id is not None else batch)
             for i, batch in pairs.items()
             if (args.type_id is None or args.type_id in batch)
             and (args.patch is None or i == args.patch)
             and (args.after is None or patches[i][2] == args.after)}
    total = sum(map(len, pairs.values()))
    print(f'Candidates: {total} type comparisons across {len(pairs)} patches')
    if args.dry_run:
        for i in sorted(pairs, reverse=True):
            print(i, patches[i][1], '->', patches[i][2], len(pairs[i]),
                  pairs[i][args.type_id] if args.type_id is not None else '')
        return
    dirty = set(parts) if convert else set()
    collect(patches, parts, pairs, args.cache, offline=args.offline, dirty=dirty, fleet=fleet, batch_size=args.batch_size,
            max_pairs=len(pairs) if args.all else args.max_pairs, max_types=total if args.all else args.max_types,
            retry_failed=args.retry_failed, refresh=args.refresh)
    for part in sorted(dirty):
        write_script(data / f'{part}.js', f'window.parts[{part}]', parts[part])
    if convert:
        write_script(data / 'catalog.js', 'window.archive', catalog)
        version = args.site / 'history-version.json'
        if version.is_file():
            state = json.loads(version.read_bytes())
            state['pathBuild'] = None
            state.get('inputs', {}).pop('paths', None)
            replace(version, (json.dumps(state, indent=2) + '\n').encode())
    print('Updated shards:', len(dirty))


if __name__ == '__main__':
    main()
