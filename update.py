"""Daily Pages build. Publish only when a source or the generator changed."""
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

import lzfse

import export
import hoboleaks

HOBO = 'Inomares/hoboleaks'
SDE = 'EstamelGG/EveSDE_3.0'
PATHS = 'https://eve-sotiyo.vanquisher.online/shipyard/'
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
    tree = read_json(API + HOBO + '/git/trees/HEAD')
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
    paths = read_json(PATHS + 'latest.json')
    if not all(re.fullmatch('[0-9a-f]{64}', metadata[key]) for key in ('sde_sha256', 'icon_sha256')):
        raise ValueError('Invalid SDE release checksums')
    if paths['db'] != f"{int(paths['build'])}.{int(paths['patch'])}.sqlite.lzfse":
        raise ValueError('Unexpected Shipyard database path')
    source = sha256()
    for pattern in ('*.py', '*.html', '*.css', '*.js', '*.svg', 'requirements.txt'):
        for file in sorted(ROOT.glob(pattern)):
            source.update(sha256(file.read_bytes()).digest())
    inputs = dict(tranquility=sha256(json.dumps(pages, sort_keys=True).encode()).hexdigest(),
                  generator=source.hexdigest(), release=tag, sde=metadata['sde_sha256'],
                  icons=metadata['icon_sha256'], paths=paths['db'])
    return dict(site='hobo-history', inputs=inputs, revision=tree['sha'],
                build=build, pathBuild=int(paths['build'])), pages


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
        'paths': (inputs['paths'], PATHS + inputs['paths'], None),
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
        for name in ('types.jsonl', 'graphics.jsonl'):
            archive.extract(name, work)
    with ZipFile(paths['dogma']) as archive:
        archive.extract('db/item_db.sqlite', work)
    (work / 'catalog.sqlite').write_bytes(lzfse.decompress(paths['paths'].read_bytes()))
    return paths['icons']


def generate(state, pages, previous, cache, output):
    if output.exists():
        raise FileExistsError('Use a new output directory')
    cache.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=cache) as directory:
        work = Path(directory)
        timeline = history(state['revision'], pages, cache, work)
        patches = timeline[0]
        state.update(lastDate=patches[-1][0], lastBuild=patches[-1][2], comparisons=len(patches))
        if previous and (state['lastDate'] < previous['lastDate'] or state['comparisons'] < previous['comparisons']):
            raise ValueError('Refusing to replace the site with an incomplete timeline')
        icons = prepare(state, cache, work)
        export.build(timeline, state, output, work, icons, cache / 'history' / 'icons')
        (output / 'history-version.json').write_text(json.dumps(state, indent=2) + '\n')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--site-url', help='Check the published site and write a CI build plan')
    parser.add_argument('--plan', type=Path)
    parser.add_argument('--cache', type=Path, default=ROOT / '.cache')
    parser.add_argument('--output', type=Path, default=ROOT / '_site')
    args = parser.parse_args()
    if args.plan and not args.site_url:
        state, pages, previous = json.loads(args.plan.read_text())
    else:
        previous = published(args.site_url)
        state, pages = plan()
    if args.site_url:
        if not args.plan:
            parser.error('--site-url requires --plan')
        changed = not previous or previous['inputs'] != state['inputs'] or os.getenv('GITHUB_EVENT_NAME') == 'workflow_dispatch'
        print('Build required' if changed else 'No changes. Skipping cache restore, build and deployment.')
        args.plan.write_text(json.dumps([state, pages, previous]))
        with open(os.environ['GITHUB_OUTPUT'], 'a') as stream:
            print('changed=' + str(changed).lower(), file=stream)
            print('history=' + state['inputs']['tranquility'], file=stream)
            for name, (filename, _, _) in packages(state).items():
                print(f'{name}={filename}', file=stream)
        return
    generate(state, pages, previous, args.cache, args.output)


if __name__ == '__main__':
    main()
