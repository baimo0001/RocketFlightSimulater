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

        # The windowed frozen executable must route spawn child arguments via
        # freeze_support, without recursively starting a GUI or parsing them.
        config = Path(scratch) / 'dispersion-config.json'
        config.write_text(json.dumps({'latitude_deg': 30., 'longitude_deg': 120.}), encoding='utf-8')
        runs = []
        for workers in (1, 2):
            output = Path(scratch) / f'落点报告-{workers}'
            subprocess.run([str(executable), '--monte-carlo', '6', '--seed', '77', '--workers', str(workers),
                            '--mc-config', str(config), '--export', str(output)],
                           cwd=scratch, check=True, timeout=120)
            result = json.loads((output/'result.json').read_text(encoding='utf-8'))
            assert result['completed'] == 6 and result['summary']['counts']['valid_landings'] == 6, result
            assert (output/'map.html').is_file() and (output/'landing.geojson').is_file()
            assert len(list(output.glob('dispersion_*.png'))) == 3
            runs.append(result['trials'])
        assert runs[0] == runs[1], 'Seed replay changed with frozen process count'
        gui = Path(scratch) / '散布窗口'
        subprocess.run([str(executable), '--smoke-dispersion', str(gui)],
                       cwd=scratch, check=True, timeout=120)
        assert not (gui/'error.txt').exists(), (gui/'error.txt').read_text(encoding='utf-8')
        state = json.loads((gui/'smoke.json').read_text(encoding='utf-8'))
        assert state['ok'] and state['workers'] == 2 and state['completed'] == 6, state
        assert state['plots'] == ['dispersion_scatter', 'dispersion_deployment', 'dispersion_sensitivity'], state
        print(f'{archive.name}: frozen Monte Carlo, seed replay, GUI three plots and geographic report passed', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('archive', type=Path)
    smoke(parser.parse_args().archive.resolve())
