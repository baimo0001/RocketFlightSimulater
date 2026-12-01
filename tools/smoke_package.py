"""Start the extracted desktop bundle and verify the sample reports."""

import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile


def smoke(archive):
    with tempfile.TemporaryDirectory(prefix='NebulaRocket-') as scratch:
        extracted = Path(scratch) / '便携包 测试'
        extracted.mkdir()
        if sys.platform == 'darwin':
            subprocess.run(['ditto', '-x', '-k', str(archive), str(extracted)], check=True)
            app = extracted / 'NebulaRocket.app'
            executable = app / 'Contents' / 'MacOS' / 'NebulaRocket'
            examples = app / 'Contents' / 'Resources' / 'examples'
            subprocess.run(['codesign', '--verify', '--deep', '--strict', str(app)], check=True)
        elif sys.platform == 'win32':
            with zipfile.ZipFile(archive) as bundle:
                bundle.extractall(extracted)
            executable = extracted / 'NebulaRocket' / 'NebulaRocket.exe'
            examples = executable.parent / '_internal' / 'examples'
        else:
            raise SystemExit('This smoke test requires the packaged application’s operating system.')
        assert executable.is_file(), f'Missing application executable: {executable}'

        for index, name in enumerate(('教学演示', '内弹道演示')):
            output = Path(scratch) / name
            arguments = ('--project', str(examples / f'{name}.json'),
                         '--smoke-test', str(output), '--smoke-no-screenshots')
            command = [str(executable), *arguments]
            if sys.platform == 'darwin' and index == 0:
                command = ['open', '-W', '-n', str(app), '--args', *arguments]
            subprocess.run(command, check=True, cwd=scratch, timeout=120)
            error = output / 'error.txt'
            if error.is_file():
                raise AssertionError(error.read_text(encoding='utf-8'))
            status = json.loads((output / 'smoke.json').read_text(encoding='utf-8'))
            assert status['ok'] and status['plots'] == ['flight', 'motor', 'stability'], status
            assert status['status'] == 'landed' and status['summary']['apogee_m'] > 0, status
            assert (output / 'report' / 'report.html').stat().st_size > 0
            assert len(list((output / 'report').glob('*.png'))) == 3
            saved_curve = (output / 'curve.svg').read_text(encoding='utf-8')
            assert '<svg' in saved_curve[:1024] and '高度 / m' in saved_curve
            print(f'{archive.name} / {name}: GUI, three charts and report passed', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('archive', type=Path)
    smoke(parser.parse_args().archive.resolve())
