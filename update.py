"""Build Pages from a verified daily archive or prepare a local bootstrap site."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import gzip
from hashlib import file_digest, sha1, sha256
import json
import os
from pathlib import Path
import re
import subprocess
import tarfile
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from zipfile import ZipFile
import zlib

import export
import hoboleaks

HOBO = 'Inomares/hoboleaks'
SDE = 'EstamelGG/EveSDE_3.0'
API = 'https://api.github.com/repos/'
PAGE = re.compile(r'Tranquility_[0-9]+-[0-9]+(?:_Fixed)?\.html')
ROOT = Path(__file__).resolve().parent


def read_json(url):
    request = Request(url, headers={'User-Agent': 'EVE-History'})
    if url.startswith(API) and (token := os.getenv('GITHUB_TOKEN')):
        request.add_unredirected_header('Authorization', f'Bearer {token}')
    with urlopen(request, timeout=45) as response:
        return json.load(response)


def published(site):
    if not site:
        return None
    base = site.rstrip('/') + '/'
    try:
        state = read_json(base + 'history-version.json')
    except HTTPError as error:
        if error.code != 404:
            raise
        try:
            with urlopen(base, timeout=30):
                raise ValueError('Pages already hosts another site. Use a dedicated repository.')
        except HTTPError as home:
            if home.code != 404:
                raise
            return None
    if state.get('site') != 'hobo-history':
        raise ValueError('Unrecognized site metadata')
    return state


def page_hashes(tree):
    if tree['truncated'] or not re.fullmatch('[0-9a-f]{40}', tree['sha']):
        raise ValueError('Incomplete Hoboleaks index')
    pages = {entry['path']: entry['sha'] for entry in tree['tree']
             if entry['type'] == 'blob' and PAGE.fullmatch(entry['path'])}
    if any(not re.fullmatch('[0-9a-f]{40}', digest) for digest in pages.values()):
        raise ValueError('Invalid Tranquility blob ID')
    if not pages:
        raise ValueError('No Tranquility pages in the upstream tree')
    return {name: digest for name, digest in pages.items()
            if name.removesuffix('.html') + '_Fixed.html' not in pages}


def plan():
    # Raw downloads need a commit, not the SHA of its root tree.
    revision = read_json(API + HOBO + '/commits/HEAD')['sha']
    if not re.fullmatch('[0-9a-f]{40}', revision):
        raise ValueError('Invalid Hoboleaks revision')
    tree = read_json(API + HOBO + '/git/trees/' + revision)
    pages = page_hashes(tree)
    release = read_json(API + SDE + '/releases/latest')
    tag = release['tag_name']
    if not re.fullmatch(r'sde-build-\d+(?:\.\d+)?', tag):
        raise ValueError('Unexpected SDE tag')
    base = f'https://github.com/{SDE}/releases/download/{tag}/'
    metadata = read_json(base + 'metadata.json')
    build = int(metadata['build_number'])
    if tag.split('.')[0] != 'sde-build-' + str(build):
        raise ValueError('SDE metadata and tag disagree')
    if not all(re.fullmatch('[0-9a-f]{64}', metadata[key]) for key in ('sde_sha256', 'icon_sha256')):
        raise ValueError('Invalid SDE release checksums')
    source = sha256()
    for pattern in ('*.py', '*.html', '*.css', '*.js', '*.svg', 'requirements.txt'):
        for file in sorted(ROOT.glob(pattern)):
            source.update(sha256(file.read_bytes()).digest())
    inputs = dict(tranquility=sha256(json.dumps(pages, sort_keys=True).encode()).hexdigest(),
                  generator=source.hexdigest(), release=tag, sde=metadata['sde_sha256'],
                  icons=metadata['icon_sha256'])
    return dict(site='hobo-history', inputs=inputs, revision=revision,
                build=build, pathBuild=None), pages


def matches(path, digest):
    if not digest:
        return True
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest() == digest


def download(url, target, digest=None):
    subprocess.run(['curl', '--fail', '--silent', '--show-error', '--location', '--proto', '=https',
                    '--retry', '3', '--retry-all-errors', '--max-time', '600', '--output', str(target), url], check=True)
    if not matches(target, digest):
        raise ValueError(f'Checksum mismatch for {target.name}')


def patch_cache(cache):
    parser_id = sha256((ROOT / 'hoboleaks.py').read_bytes()).hexdigest()
    return cache / 'history' / parser_id


def history(revision, pages, cache, work):
    folder = patch_cache(cache)
    folder.mkdir(parents=True, exist_ok=True)
    parsed = {}
    missing = {}
    for name, digest in pages.items():
        try:
            parsed[name] = json.loads(gzip.decompress((folder / digest).read_bytes()))
        except (OSError, EOFError, ValueError, zlib.error):
            missing[name] = digest

    def ingest(name, content):
        blob = sha1(f'blob {len(content)}\0'.encode() + content).hexdigest()
        if blob != missing[name]:
            raise ValueError(f'Git blob mismatch: {name}')
        result = hoboleaks.parse(content)
        payload = json.dumps(result, ensure_ascii=False, separators=(',', ':')).encode()
        target = work / blob
        target.write_bytes(gzip.compress(payload, compresslevel=3))
        target.replace(folder / blob)
        parsed[name] = result

    print(f'Tranquility: {len(parsed)} cached, {len(missing)} to parse', flush=True)
    if not parsed:
        archive_path = work / 'hobo.tar.gz'
        download(f'https://codeload.github.com/{HOBO}/tar.gz/{revision}', archive_path)
        with tarfile.open(archive_path, 'r|gz') as archive:
            for entry in archive:
                path = Path(entry.name)
                if entry.isfile() and len(path.parts) == 2 and path.name in missing:
                    ingest(path.name, archive.extractfile(entry).read())
    else:
        for name in missing:
            print('Fetching', name, flush=True)
            download(f'https://raw.githubusercontent.com/{HOBO}/{revision}/{name}', work / name)
            ingest(name, (work / name).read_bytes())
    if parsed.keys() != pages.keys():
        raise ValueError('Incomplete Tranquility archive')
    return hoboleaks.merge(parsed)


def packages(state):
    inputs = state['inputs']
    base = f"https://github.com/{SDE}/releases/download/{inputs['release']}/"
    official = f"eve-online-static-data-{state['build']}-jsonl.zip"
    return {
        'dogma': (inputs['sde'] + '.zip', base + 'sde.zip', inputs['sde']),
        'icons': (inputs['icons'] + '.zip', base + 'icons.zip', inputs['icons']),
        'official': (official, 'https://developers.eveonline.com/static-data/tranquility/' + official, None),
    }


def prepare(state, cache, work):
    def fetch(spec):
        filename, url, digest = spec
        target = cache / filename
        if target.is_file() and matches(target, digest):
            return target
        print('Fetching', filename, flush=True)
        temporary = work / filename
        download(url, temporary, digest)
        temporary.replace(target)
        return target

    sources = packages(state)
    with ThreadPoolExecutor(len(sources)) as pool:
        paths = dict(zip(sources, pool.map(fetch, sources.values())))
    with ZipFile(paths['official']) as archive:
        for name in ('types.jsonl', 'graphics.jsonl', 'icons.jsonl'):
            archive.extract(name, work)
    with ZipFile(paths['dogma']) as archive:
        archive.extract('db/item_db.sqlite', work)
    return paths['icons']


def archive_inputs(root):
    if not (root / 'manifest.json').is_file() or not (root / 'current/ships.json.gz').is_file():
        raise ValueError('Missing fleet archive. Initialize and commit data/ locally first.')
    from fleet_archive import FleetArchive
    archive = FleetArchive(root)
    archive.verify()
    if not archive.watermark or not archive.completed_ids():
        raise ValueError('Empty fleet archive. Complete local backfill first.')
    # The manifest identifies the verified snapshot and reverse differences.
    return dict(archive=sha256((root / 'manifest.json').read_bytes()).hexdigest(),
                watermark=archive.watermark)


def generate(state, pages, previous, cache, output, archive=None):
    if output.exists():
        raise FileExistsError('Use a new output directory')
    inputs = state['inputs']
    if archive is not None:
        if any(inputs.get(k) != v for k, v in archive_inputs(archive).items()):
            raise ValueError('Archive changed since planning')
    elif 'archive' in inputs:
        raise ValueError('Missing --archive for daily build')
    cache.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=cache) as directory:
        work = Path(directory)
        timeline = history(state['revision'], pages, cache, work)
        patches = timeline[0]
        state.update(lastDate=patches[-1][0], lastBuild=patches[-1][2], comparisons=len(patches))
        if previous and (state['lastDate'] < previous['lastDate'] or state['comparisons'] < previous['comparisons']):
            raise ValueError('Refusing to replace the site with an incomplete timeline')
        if archive is not None and inputs['watermark'] not in patches:
            raise ValueError('Archive watermark missing from upstream timeline')
        icons = prepare(state, cache, work)
        options = dict(archive=archive) if archive is not None else dict(max_types=0, max_pairs=0)
        export.build(timeline, state, output, work, icons, cache / 'history' / 'icons',
                     asset_cache=cache / 'assets', **options)
        if archive is not None:
            inputs.update(archive_inputs(archive))
            if inputs['watermark'] != patches[-1]:
                raise ValueError('Incomplete daily archive')
        (output / 'history-version.json').write_text(json.dumps(state, indent=2) + '\n')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--site-url', help='Check the published site and write a CI build plan')
    parser.add_argument('--plan', type=Path)
    parser.add_argument('--cache', type=Path, default=ROOT / '.cache')
    parser.add_argument('--output', type=Path, default=ROOT / '_site')
    parser.add_argument('--archive', type=Path, help='Existing, verified fleet archive')
    parser.add_argument('--max-types', type=int, choices=[0], help='Local bootstrap without fleet sampling')
    args = parser.parse_args()
    if args.archive is None and (os.getenv('GITHUB_ACTIONS') == 'true' or
                                 (not args.site_url and args.max_types != 0)):
        parser.error('Use --archive data or bootstrap locally with --max-types 0')
    if args.archive is not None and args.max_types is not None:
        parser.error('--max-types 0 is only for local bootstrap')
    if args.plan and not args.site_url:
        state, pages, previous = json.loads(args.plan.read_text())
    else:
        saved = archive_inputs(args.archive) if args.archive is not None else {}
        previous = published(args.site_url)
        if previous and saved and previous['inputs'].get('watermark', []) > saved['watermark']:
            raise ValueError('Committed archive is behind Pages')
        state, pages = plan()
        state['inputs'].update(saved)
    if args.site_url:
        if not args.plan:
            parser.error('--site-url requires --plan')
        changed = (not previous or previous['inputs'] != state['inputs'] or
                   (not args.archive and os.getenv('GITHUB_EVENT_NAME') == 'workflow_dispatch'))
        print('Build required' if changed else 'No changes. Skipping cache restore, build and deployment.')
        args.plan.write_text(json.dumps([state, pages, previous]))
        with open(os.environ['GITHUB_OUTPUT'], 'a') as stream:
            print('changed=' + str(changed).lower(), file=stream)
            print('history=' + state['inputs']['tranquility'], file=stream)
            for name, (filename, _, _) in packages(state).items():
                print(f'{name}={filename}', file=stream)
        return
    generate(state, pages, previous, args.cache, args.output, args.archive)


if __name__ == '__main__':
    main()
