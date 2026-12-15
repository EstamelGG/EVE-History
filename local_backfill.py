"""Pack a finished collect_history.py fleet cache without downloads or site edits."""
import argparse
from collections import Counter
from pathlib import Path

from collect_history import discover, load_fleet, patch_indices, read_script


def selection(site):
    data = site / 'data'
    catalog = read_script(data / 'catalog.js', 'window.archive')
    patches = catalog['patches']
    patch_indices(patches)
    ships = {row[0]: row for row in catalog['items'] if row[3] == 6}
    parts = {}
    for part in sorted({tid // 500 for tid in ships}):
        rows = read_script(data / f'{part}.js', f'window.parts[{part}]')
        # Never substitute reports embedded in a site for CLI checkpoints.
        parts[part] = {int(tid): detail[:5] for tid, detail in rows.items() if int(tid) in ships}
    if sum(map(len, parts.values())) != len(ships):
        raise ValueError('Missing ship details in site')
    pairs = discover(parts, ships, catalog['resources'], legacy=catalog.get('pathBuild') is not None)
    if not pairs or not pairs.keys() <= set(range(len(patches))):
        raise ValueError('No fleet triggers or invalid patch index')
    return patches, sorted((patches[i], roster) for i, roster in pairs.items())


def pack(site, cache, archive, protected_builds=()):
    patches, selected = selection(site)
    expected = [patch for patch, _ in selected]
    requested = set(protected_builds)
    candidates = {b for p in expected for b in p[1:3]}
    if not requested <= candidates or any(type(b) is not int or b <= 0 for b in requested):
        raise ValueError(f'Protected builds must belong to fleet candidates: {requested - candidates}')

    def load(patch, roster):
        return load_fleet(cache, patch, roster, requested.intersection(patch[1:3]))

    # Preflight before opening the archive. Keep at most one patch in memory
    # and recheck during packing in case the collector replaced a checkpoint.
    errors = []
    used = set()
    for patch, roster in selected:
        try:
            stats = load(patch, roster)[1]
            if stats['protected']:
                used.update(requested.intersection(patch[1:3]))
                print(f"Protected gap {patch}: {stats['protected']} ships, "
                      f"{stats['withSide']} with independent side evidence")
        except ValueError as exc:
            errors.append(str(exc))
    if errors:
        raise ValueError('\n'.join(errors))
    if requested - used:
        raise ValueError(f'No missing reports for protected builds: {requested - used}')

    from fleet_archive import FleetArchive
    target = FleetArchive(archive)
    completed = target.completed_ids()
    if (completed != expected[:len(completed)] or
            (target.watermark and target.watermark not in patches)):
        raise ValueError('Existing archive does not match this backfill')
    counts = Counter()
    for (patch, roster), (saved, reports) in zip(
            reversed(selected[:len(completed)]), target.iter_reports(), strict=True):
        cached, stats = load(patch, roster)
        if saved != patch or reports != cached:
            raise ValueError(f'Existing archive differs from cache for {patch}')
        counts.update(stats)
    for patch, roster in selected[len(completed):]:
        reports, stats = load(patch, roster)
        counts.update(stats)
        target.append(patch, reports)
    if target.watermark != max(patches):
        target.publish(expected, max(patches))
    target.verify()
    print(f'Packed {len(expected)} patches, {len(selected[0][1])} ships:', dict(counts))
    return dict(counts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--site', required=True, type=Path)
    parser.add_argument('--cache', required=True, type=Path,
                        help='Asset cache root containing reports/fleet and optional reports/sides/<build>.json.gz')
    parser.add_argument('--archive', required=True, type=Path)
    parser.add_argument('--protected-build', action='append', type=int, default=[],
                        help='Officially protected binary index build with missing reports (repeatable)')
    args = parser.parse_args()
    pack(args.site, args.cache, args.archive, args.protected_build)


if __name__ == '__main__':
    main()
