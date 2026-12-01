"""One-off promotion of the tested v1.2.1 build; never rebuild native ZIPs."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import zipfile

TAG = 'v1.2.1'
COMMIT = 'f77d97d67553539434607cc34b068576b218308e'
BUILD = '46721045302'
RELEASE = 465322129
REPOSITORY = 'baimo0001/RocketFlightSimulater'
NATIVE = {
    'NebulaRocket-Windows-v1.2.1.zip': '774b3e78c50fe2c5eaecc286db87ab018f454686281caed568101e1d57760860',
    'NebulaRocket-macOS-arm64-v1.2.1.zip': 'ab802845fbd60f53e37e05f264837f174fe46ef20a9201714f228dacc78ab61f',
    'NebulaRocket-macOS-x86_64-v1.2.1.zip': '7bd83d9d378c646353028cd336d371463b80e467f5942e879b9374e2b9b68045',
}

def command(*args, capture=False, input=None):
    result = subprocess.run(args, input=input, text=True, encoding='utf-8',
                            stdout=subprocess.PIPE if capture else None, check=True)
    return result.stdout if capture else None

def api(path, method='GET', payload=None):
    args = ['gh', 'api', '--method', method, f'repos/{REPOSITORY}/{path}']
    if payload is not None:
        args.extend(['--input', '-'])
    return json.loads(command(*args, capture=True,
                             input=json.dumps(payload) if payload is not None else None))

def prepare(artifacts, output):
    assert command('git', 'rev-parse', TAG + '^{commit}', capture=True).strip() == COMMIT
    candidates = {}
    for source in artifacts.rglob('NebulaRocket-*.zip'):
        if source.name in NATIVE:
            assert source.name not in candidates, source.name
            candidates[source.name] = source
    assert set(candidates) == set(NATIVE), candidates
    output.mkdir(parents=True, exist_ok=True)
    for name, source in candidates.items():
        assert hashlib.sha256(source.read_bytes()).hexdigest() == NATIVE[name], name
        if source.resolve() != (output / name).resolve():
            shutil.copy2(source, output / name)
    archive = output / f'NebulaRocket-Source-{TAG}.zip'
    command('git', '-c', 'core.autocrlf=false', '-c', 'core.eol=lf', 'archive',
            '--format=zip', '--prefix=RocketFlightSimulater-v1.2.1/',
            '--output=' + str(archive.resolve()), TAG + '^{commit}')
    tree = command('git', 'ls-tree', '-r', '-z', TAG, capture=True)
    blobs = {record.split('\t', 1)[1]: record.split('\t', 1)[0].split()[2]
             for record in tree.split('\0') if record}
    with zipfile.ZipFile(archive) as source:
        prefix = 'RocketFlightSimulater-v1.2.1/'
        members = {name[len(prefix):]: name for name in source.namelist() if not name.endswith('/')}
        assert set(members) == set(blobs)
        for name, member in members.items():
            data = source.read(member)
            assert hashlib.sha1(f'blob {len(data)}\0'.encode() + data).hexdigest() == blobs[name], name
    assert len(blobs) == 45
    expected = {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                for path in sorted(output.glob('NebulaRocket-*.zip'))}
    assert set(expected) == set(NATIVE) | {archive.name}
    sums = output / 'SHA256SUMS.txt'
    sums.write_text(''.join(digest + '  ./' + name + '\n' for name, digest in expected.items()), encoding='utf-8')
    expected[sums.name] = hashlib.sha256(sums.read_bytes()).hexdigest()
    print('Verified three original native ZIP hashes and all 45 source blobs.', flush=True)
    return expected

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--prepare-only', action='store_true')
    parser.add_argument('--artifacts', type=Path, default=Path('verified-artifacts'))
    parser.add_argument('--output', type=Path, default=Path('release'))
    args = parser.parse_args()
    if not args.prepare_only:
        assert os.environ.get('GITHUB_ACTIONS') == 'true'
        run = api(f'actions/runs/{BUILD}')
        assert run['head_sha'] == COMMIT and run['conclusion'] == 'success'
        jobs = api(f'actions/runs/{BUILD}/jobs')['jobs']
        assert len([job for job in jobs if job['name'].startswith('Build and test')
                    and job['conclusion'] == 'success']) == 3
        command('gh', 'run', 'download', BUILD, '--repo', REPOSITORY, '--dir', str(args.artifacts))
    expected = prepare(args.artifacts, args.output)
    if args.prepare_only:
        return
    release = api(f'releases/{RELEASE}')
    assert release['tag_name'] == TAG and release['draft']
    assert {asset['name'] for asset in release['assets']} <= set(expected)
    paths = [str(args.output / name) for name in expected]
    command('gh', 'release', 'upload', TAG, *paths, '--repo', REPOSITORY, '--clobber')
    assets = api(f'releases/{RELEASE}/assets')
    assert {asset['name'] for asset in assets} == set(expected)
    for asset in assets:
        assert asset['state'] == 'uploaded'
        assert asset['size'] == (args.output / asset['name']).stat().st_size
        assert asset['digest'] == 'sha256:' + expected[asset['name']], asset['name']
        print('GitHub upload digest matched:', asset['name'], flush=True)
    body = release['body'] + ('\n附件发布核验：[发布任务](https://github.com/' + REPOSITORY
                              + '/actions/runs/' + os.environ['GITHUB_RUN_ID'] + ')。\n')
    published = api(f'releases/{RELEASE}', 'PATCH', {'draft': False, 'make_latest': 'true', 'body': body})
    assert not published['draft'] and not published['prerelease']
    print('Published:', published['html_url'], flush=True)

if __name__ == '__main__':
    main()
