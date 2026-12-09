"""Publish the three tested v1.4.0 ZIPs without rebuilding native applications."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import zipfile

REPOSITORY = 'baimo0001/RocketFlightSimulater'
TAG = 'v1.4.0'
COMMIT = '3e28f1084b64c904976c83118068096db3a68f0b'
TESTED_COMMIT = '9385fb648256a734b5bc37a3fff6e9b89c8c3e94'
TREE = '9a42b13145b4cc5e8df3e18e73c857d28821fc23'
BUILD = '48291441871'
NATIVE = {
    'NebulaRocket-Windows-v1.4.0.zip': '9081cce9aa592bf20a389a89d8a05e1328e2c978f9643f0a0c15266521cebf9b',
    'NebulaRocket-macOS-arm64-v1.4.0.zip': '8c62256bd3c3112982c4add8e6fee9e5a4b3cdf9ebc35bf0df6f95cb31712e58',
    'NebulaRocket-macOS-x86_64-v1.4.0.zip': 'c715739328c0e910dca1a641c699f76d94927a09f9166197f699ec996f621ca2',
}


def command(*args, capture=False):
    result = subprocess.run(args, text=True, encoding='utf-8',
                            stdout=subprocess.PIPE if capture else None, check=True)
    return result.stdout if capture else None


def api(path, method='GET', payload=None, missing_ok=False):
    args = ['gh', 'api', '--method', method, f'repos/{REPOSITORY}/{path}']
    if payload is not None:
        args += ['--input', '-']
    result = subprocess.run(args, input=json.dumps(payload) if payload is not None else None,
                            text=True, encoding='utf-8', stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE)
    if result.returncode:
        if missing_ok and ('HTTP 404' in result.stderr or '"status": "404"' in result.stdout):
            return None
        raise RuntimeError(f'GitHub API failed for {method} {path}: {result.stderr}')
    return json.loads(result.stdout)


def prepare(artifacts, output):
    for sha in (COMMIT, TESTED_COMMIT):
        assert command('git', 'rev-parse', sha+'^{tree}', capture=True).strip() == TREE
    command('git', 'merge-base', '--is-ancestor', COMMIT, 'origin/main')
    candidates = {}
    for source in artifacts.rglob('NebulaRocket-*.zip'):
        if source.name in NATIVE:
            assert source.name not in candidates, source.name
            candidates[source.name] = source
    assert set(candidates) == set(NATIVE), sorted(candidates)
    output.mkdir(parents=True, exist_ok=True)
    for name, source in candidates.items():
        assert hashlib.sha256(source.read_bytes()).hexdigest() == NATIVE[name], name
        with zipfile.ZipFile(source) as archive:
            assert archive.testzip() is None, name
        if source.resolve() != (output/name).resolve():
            shutil.copy2(source, output/name)
    archive = output/f'NebulaRocket-Source-{TAG}.zip'
    prefix = f'RocketFlightSimulater-{TAG}/'
    command('git', '-c', 'core.autocrlf=false', '-c', 'core.eol=lf', 'archive', '--format=zip',
            '--prefix='+prefix, '--output='+str(archive.resolve()), COMMIT)
    tree = command('git', '-c', 'core.quotepath=false', 'ls-tree', '-r', '-z', COMMIT, capture=True)
    blobs = {record.split('\t', 1)[1]: record.split('\t', 1)[0].split()[2]
             for record in tree.split('\0') if record}
    with zipfile.ZipFile(archive) as source:
        members = {name[len(prefix):]: name for name in source.namelist() if not name.endswith('/')}
        assert set(members) == set(blobs)
        for name, member in members.items():
            data = source.read(member)
            assert hashlib.sha1(f'blob {len(data)}\0'.encode()+data).hexdigest() == blobs[name], name
    expected = {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                for path in sorted(output.glob('NebulaRocket-*.zip'))}
    assert set(expected) == set(NATIVE) | {archive.name}
    sums = output/'SHA256SUMS.txt'
    sums.write_text(''.join(digest+'  '+name+'\n' for name, digest in expected.items()), encoding='utf-8')
    expected[sums.name] = hashlib.sha256(sums.read_bytes()).hexdigest()
    print(f'Verified three tested native ZIPs and {len(blobs)} source blobs at the merged main commit.', flush=True)
    return expected


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--prepare-only', action='store_true')
    parser.add_argument('--artifacts', type=Path, default=Path('verified-artifacts'))
    parser.add_argument('--output', type=Path, default=Path('release'))
    args = parser.parse_args()
    if not args.prepare_only:
        assert os.environ.get('GITHUB_ACTIONS') == 'true'
        assert os.environ.get('GITHUB_REPOSITORY') == REPOSITORY
        run = api(f'actions/runs/{BUILD}')
        assert run['head_sha'] == TESTED_COMMIT and run['conclusion'] == 'success'
        jobs = api(f'actions/runs/{BUILD}/jobs?per_page=100')['jobs']
        passed = {job['name'] for job in jobs if job['conclusion'] == 'success'}
        assert {'Build and test Windows-x64', 'Build and test macOS-arm64',
                'Build and test macOS-x86_64'} <= passed
        assert api(f'git/commits/{COMMIT}')['tree']['sha'] == TREE
        command('gh', 'run', 'download', BUILD, '--repo', REPOSITORY, '--dir', str(args.artifacts))
    expected = prepare(args.artifacts, args.output)
    if args.prepare_only:
        return
    tag = api('git/ref/tags/'+TAG, missing_ok=True)
    if tag is None:
        api('git/refs', 'POST', {'ref':'refs/tags/'+TAG, 'sha':COMMIT})
    else:
        assert tag['object']['type'] == 'commit' and tag['object']['sha'] == COMMIT
    body = command('git', 'show', COMMIT+':docs/releases/'+TAG+'.md', capture=True)
    body += f'\n\n附件来自已通过的[三平台构建](https://github.com/{REPOSITORY}/actions/runs/{BUILD})，'
    body += '其源码与合并后的主分支完全相同；三个原始安装包未经重新打包。\n'
    body += f'\n[附件发布核验](https://github.com/{REPOSITORY}/actions/runs/{os.environ["GITHUB_RUN_ID"]})。\n'
    release = api('releases/tags/'+TAG, missing_ok=True)
    if release is None:
        release = api('releases', 'POST', {'tag_name':TAG, 'target_commitish':COMMIT,
                      'name':'RocketFlightSimulater '+TAG, 'body':body,
                      'draft':True, 'prerelease':False})
    assert release['tag_name'] == TAG
    if release['draft']:
        assert {asset['name'] for asset in release['assets']} <= set(expected)
        command('gh', 'release', 'upload', TAG, *[str(args.output/name) for name in expected],
                '--repo', REPOSITORY, '--clobber')
    assets = api(f'releases/{release["id"]}/assets?per_page=100')
    assert {asset['name'] for asset in assets} == set(expected)
    for asset in assets:
        assert asset['state'] == 'uploaded'
        assert asset['size'] == (args.output/asset['name']).stat().st_size
        assert asset['digest'] == 'sha256:'+expected[asset['name']], asset['name']
        print('Uploaded asset digest matched:', asset['name'], flush=True)
    if release['draft']:
        release = api(f'releases/{release["id"]}', 'PATCH',
                      {'draft':False, 'prerelease':False, 'make_latest':'true', 'body':body})
    assert not release['draft'] and not release['prerelease']
    print('Published:', release['html_url'], flush=True)


if __name__ == '__main__':
    main()
