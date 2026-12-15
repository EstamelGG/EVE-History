"""Daily Pages build. Publish only when a source or the generator changed."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from zipfile import ZipFile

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
    with urlopen(Request(url, headers={'User-Agent': 'EVE-HoboHistory/1.0'}), timeout=45) as response:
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
    if not pages:
        raise ValueError('No Tranquility pages in the upstream tree')
    return pages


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
    if paths['db'] != f"{int(paths['build'])}.{int(paths['patch'])}.sqlite.lzfse":
        raise ValueError('Unexpected Shipyard database path')
    source = sha256()
    for pattern in ('*.py', '*.html', '*.css', '*.js', '*.svg', 'requirements.txt'):
        for file in sorted(ROOT.glob(pattern)):
            source.update(sha256(file.read_bytes()).digest())
    inputs = dict(tranquility=sha256(json.dumps(pages, sort_keys=True).encode()).hexdigest(),
                  generator=source.hexdigest(), release=tag, sde=metadata['sde_sha256'],
                  icons=metadata['icon_sha256'], paths=paths['db'])
    return dict(site='hobo-history', inputs=inputs, revision=tree['sha'], pages=len(pages),
                build=build, pathBuild=int(paths['build'])), pages


def download(url, target, digest=None):
    subprocess.run(['curl', '--fail', '--silent', '--show-error', '--location', '--proto', '=https',
                    '--retry', '3', '--retry-all-errors', '--max-time', '600', '--output', str(target), url], check=True)
    if digest and sha256(target.read_bytes()).hexdigest() != digest:
        raise ValueError(f'Checksum mismatch for {target.name}')


def fetch(state, work):
    inputs = state['inputs']
    base = f"https://github.com/{SDE}/releases/download/{inputs['release']}/"
    sde = 'https://developers.eveonline.com/static-data/tranquility/'
    jobs = [
        (f"https://codeload.github.com/{HOBO}/tar.gz/{state['revision']}", work/'hobo.tar.gz'),
        (base + 'sde.zip', work/'sde.zip', inputs['sde']),
        (base + 'icons.zip', work/'icons.zip', inputs['icons']),
        (sde + f"eve-online-static-data-{state['build']}-jsonl.zip", work/'official.zip'),
        (PATHS + inputs['paths'], work/'paths.lzfse'),
    ]
    with ThreadPoolExecutor(len(jobs)) as pool:
        futures = [pool.submit(download, *job) for job in jobs]
        for future in futures:
            future.result()


def unpack(work, pages):
    source = work / 'pages'
    source.mkdir()
    with tarfile.open(work/'hobo.tar.gz', 'r|gz') as archive:
        for entry in archive:
            name = Path(entry.name).name
            if entry.isfile() and name in pages and len(Path(entry.name).parts) == 2:
                with archive.extractfile(entry) as stream, (source/name).open('xb') as output:
                    shutil.copyfileobj(stream, output)
    if len(list(source.iterdir())) != len(pages):
        raise ValueError('Archive does not match the Tranquility index')
    with ZipFile(work/'official.zip') as archive:
        for name in ('types.jsonl', 'graphics.jsonl'):
            archive.extract(name, work)
    with ZipFile(work/'sde.zip') as archive:
        archive.extract('db/item_db.sqlite', work)
    (work/'catalog.sqlite').write_bytes(lzfse.decompress((work/'paths.lzfse').read_bytes()))


def generate(state, pages, work, output, previous):
    unpack(work, pages)
    archive = work/'events.json.gz'
    patches = hoboleaks.extract(work/'pages', archive)
    state.update(lastDate=patches[-1][0], lastBuild=patches[-1][2], comparisons=len(patches))
    if previous and (state['lastDate'] < previous['lastDate'] or state['comparisons'] < previous['comparisons']):
        raise ValueError('Refusing to replace the site with an incomplete timeline')
    export.build(argparse.Namespace(archive=archive, dogma=work/'db/item_db.sqlite', icons=work/'icons.zip',
                 paths=work/'catalog.sqlite', build=state['build'], path_build=state['pathBuild'],
                 output=output, sde=work))
    (output/'history-version.json').write_text(json.dumps(state, indent=2) + '\n')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--site-url')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    previous = published(args.site_url)
    state, pages = plan()
    changed = not previous or previous['inputs'] != state['inputs'] or os.getenv('GITHUB_EVENT_NAME') == 'workflow_dispatch'
    if changed:
        if args.output.exists():
            raise FileExistsError('Use a new output directory')
        print('Building', state, flush=True)
        with TemporaryDirectory() as work:
            fetch(state, Path(work))
            generate(state, pages, Path(work), args.output, previous)
    else:
        print('No Tranquility, SDE, appearance index or generator changes. Skipping deployment.')
    if 'GITHUB_OUTPUT' in os.environ:
        with open(os.environ['GITHUB_OUTPUT'], 'a') as stream:
            print('changed=' + str(changed).lower(), file=stream)


if __name__ == '__main__':
    main()
