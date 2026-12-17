"""Start the extracted desktop bundle and verify the sample reports."""

import argparse
import csv
import json
from pathlib import Path
import plistlib
import re
import subprocess
import sys
import tempfile
import zipfile


def smoke(archive):
    version_match = re.search(r'-v(\d+\.\d+\.\d+)\.zip$', archive.name)
    assert version_match, f'Missing package version: {archive.name}'
    expected_version = version_match.group(1)
    with tempfile.TemporaryDirectory(prefix='RocketFlightSimulator-') as scratch:
        extracted = Path(scratch) / '便携包 测试'
        extracted.mkdir()
        if sys.platform == 'darwin':
            subprocess.run(['ditto', '-x', '-k', str(archive), str(extracted)], check=True)
            app = extracted / 'RocketFlightSimulator.app'
            executable = app / 'Contents' / 'MacOS' / 'RocketFlightSimulator'
            examples = app / 'Contents' / 'Resources' / 'examples'
            with (app / 'Contents' / 'Info.plist').open('rb') as stream:
                info = plistlib.load(stream)
            assert info['CFBundleShortVersionString'] == expected_version, info
            assert info['CFBundleVersion'] == expected_version, info
            for key in ('CFBundleName', 'CFBundleDisplayName', 'CFBundleExecutable'):
                assert info[key] == 'RocketFlightSimulator', (key, info)
            subprocess.run(['codesign', '--verify', '--deep', '--strict', str(app)], check=True)
        elif sys.platform == 'win32':
            with zipfile.ZipFile(archive) as bundle:
                bundle.extractall(extracted)
            executable = extracted / 'RocketFlightSimulator' / 'RocketFlightSimulator.exe'
            examples = executable.parent / '_internal' / 'examples'
        else:
            raise SystemExit('This smoke test requires the packaged application’s operating system.')
        assert executable.is_file(), f'Missing application executable: {executable}'
        source_root = Path(__file__).resolve().parents[1]
        resources = examples.parent
        documents = ['README.md','LICENSE','CHANGELOG.md','THIRD_PARTY_NOTICES.md']
        documents += [str(path.relative_to(source_root)) for path in (source_root/'docs').rglob('*.md')]
        for relative in documents:
            expected = (source_root/relative).read_text(encoding='utf-8-sig')
            assert (resources/relative).read_text(encoding='utf-8-sig') == expected, f'Stale bundled document: {relative}'
            if sys.platform == 'win32':
                external = executable.parent/('使用说明.md' if relative=='README.md' else relative)
                assert external.read_text(encoding='utf-8-sig') == expected, f'Stale portable document: {relative}'
        print(f'{archive.name}: canonical documents, changelog and license passed',flush=True)

        for index, name in enumerate(('教学演示', '内弹道演示', '半椭圆双伞', '抛物线收缩段')):
            output = Path(scratch) / name
            arguments = ('--project', str(examples / f'{name}.json'),
                         '--smoke-test', str(output), '--smoke-no-screenshots')
            if index == 0:
                arguments += ('--drag-model','geometry')
            command = [str(executable), *arguments]
            if sys.platform == 'darwin' and index == 0:
                command = ['open', '-W', '-n', str(app), '--args', *arguments]
            subprocess.run(command, check=True, cwd=scratch, timeout=120)
            error = output / 'error.txt'
            if error.is_file():
                raise AssertionError(error.read_text(encoding='utf-8'))
            status = json.loads((output / 'smoke.json').read_text(encoding='utf-8'))
            assert status['application'] == 'RocketFlightSimulator' and status['title'].endswith(' - RocketFlightSimulator')
            assert 'RocketFlightSimulator' in (output/'report'/'report.html').read_text(encoding='utf-8')
            assert status['ok'] and status['plots'] == ['flight', 'motor', 'stability', 'aerodynamics'], status
            assert status['status'] == 'landed' and status['summary']['apogee_m'] > 0, status
            assert (output / 'report' / 'report.html').stat().st_size > 0
            flight_json=json.loads((output/'report'/'result.json').read_text(encoding='utf-8'))['flight']
            assert 'assessment' in flight_json and 'rail_exit_alpha_deg' in flight_json['summary']
            assert '模型有效性与发射条件' in (output/'report'/'report.html').read_text(encoding='utf-8')
            expected={'flight.png','motor.png','stability.png','aerodynamics.png'}
            assert expected <= {path.name for path in (output/'report').glob('*.png')}
            with (output/'report'/'aerodynamics.csv').open(encoding='utf-8-sig',newline='') as stream:
                aero=list(csv.DictReader(stream))
            assert len(aero)>10 and {'mach','reynolds','cd_model','cd_effective'} <= set(aero[0])
            saved_curve = (output / 'curve.svg').read_text(encoding='utf-8')
            assert '<svg' in saved_curve[:1024] and '高度 / m' in saved_curve
            print(f'{archive.name} / {name}: GUI, four charts and aerodynamic report passed', flush=True)

        # A synthetic trace from the packaged geometry run exercises the new
        # CSV/filter/root-finding imports, project persistence and report path.
        calibration=Path(scratch)/'标定报告'
        subprocess.run([str(executable),'--project',str(examples/'教学演示.json'),
                        '--drag-model','geometry','--calibrate',str(Path(scratch)/'教学演示'/'report'/'flight.csv'),
                        '--launch-time','0','--altitude-offset','0','--median-window','1',
                        '--export',str(calibration)],cwd=scratch,check=True,timeout=120)
        calibrated=json.loads((calibration/'result.json').read_text(encoding='utf-8'))
        assert abs(calibrated['calibration']['fitted_k']-1.)<.01
        assert (calibration/'comparison.csv').is_file() and (calibration/'calibration.png').is_file()
        assert calibrated['project']['flight_calibration']['raw_record']['source_sha256']
        print(f'{archive.name}: packaged geometry-to-altimeter calibration and overlay passed',flush=True)

        public_data = examples/'end_to_end'
        public_output = Path(scratch)/'公开合成示例'
        subprocess.run([str(executable),'--project',str(public_data/'project_A.json'),
            '--thrust-csv',str(public_data/'hx711_synthetic.csv'),'--thrust-segment','1','--thrust-zero','.25',
            '--thrust-threshold','.1','--calibrate',str(public_data/'altimeter_A.csv'),
            '--time-column','time_s','--altitude-column','altitude_m','--time-unit','s','--altitude-unit','m',
            '--launch-time','2','--altitude-offset','100','--median-window','5','--export',str(public_output)],
            cwd=scratch,check=True,timeout=120)
        public_result=json.loads((public_output/'result.json').read_text(encoding='utf-8'))
        assert abs(public_result['calibration']['fitted_k']-1.3)<.01
        assert len(public_result['project']['motor']['measurement']['raw_samples'])>300
        public_mc=Path(scratch)/'公开合成散布'
        subprocess.run([str(executable),'--project',str(public_output/'project.json'),'--monte-carlo','8','--workers','2',
            '--mc-config',str(public_data/'dispersion.json'),'--export',str(public_mc)],cwd=scratch,check=True,timeout=120)
        public_dispersion=json.loads((public_mc/'result.json').read_text(encoding='utf-8'))
        assert sum(r['status']=='landed' for r in public_dispersion['trials'])==8
        assert public_dispersion['summary']['validity']['assessed']==8
        assert public_dispersion['summary']['counts']['valid_landings']>0
        assert public_dispersion['summary']['all_landings']['count']==8
        assert '有效样本比例' in (public_mc/'report.html').read_text(encoding='utf-8')
        assert public_dispersion['project']['body']['drag_scale']==public_result['project']['body']['drag_scale']
        print(f'{archive.name}: public HX711 import, synthetic calibration and calibrated dispersion passed',flush=True)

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
            assert result['version'] == expected_version, result.get('version')
            assert result['completed'] == 6 and sum(r['status']=='landed' for r in result['trials']) == 6, result
            assert result['summary']['validity']['assessed']==6
            assert result['summary']['counts']['valid_landings']==sum(r['assessment']['model_valid'] for r in result['trials'])
            assert '离轨攻角' in (output/'report.html').read_text(encoding='utf-8')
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
        assert state['version'] == expected_version, state.get('version')
        assert state['plots'] == ['dispersion_scatter', 'dispersion_deployment', 'dispersion_sensitivity'], state
        print(f'{archive.name}: runtime version {expected_version} passed', flush=True)
        print(f'{archive.name}: frozen Monte Carlo, seed replay, GUI three plots and geographic report passed', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('archive', type=Path)
    smoke(parser.parse_args().archive.resolve())
