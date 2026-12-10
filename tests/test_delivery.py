import csv
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from rocket.project import default_project, load_project
from rocket.pipeline import run_project
from rocket.report import export_report


class DeliveryTests(unittest.TestCase):
    def test_headless_monte_carlo_cli_runs_spawn_workers_and_exports_snapshot(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / '散布 report'
            config = Path(directory) / 'config.json'
            config.write_text(json.dumps({'seed': 88, 'latitude_deg': 30,
                                          'longitude_deg': 120}), encoding='utf-8')
            process = subprocess.run([sys.executable, 'app.py', '--monte-carlo', '4',
                                      '--workers', '2', '--mc-config', str(config), '--export', str(out)],
                                     capture_output=True, timeout=45)
            self.assertEqual(process.returncode, 0, process.stderr.decode('utf-8', errors='replace'))
            saved = json.loads((out/'result.json').read_text(encoding='utf-8'))
            self.assertEqual(saved['completed'], 4)
            self.assertEqual(saved['workers'], 2)
            self.assertEqual(saved['config']['seed'], 88)
            self.assertEqual(sum(r['status']=='landed' for r in saved['trials']),4)
            self.assertEqual(saved['summary']['validity']['assessed'],4)
            self.assertEqual(saved['summary']['counts']['valid_landings'],sum(r['assessment']['model_valid'] for r in saved['trials']))
            self.assertIn('离轨攻角',(out/'report.html').read_text(encoding='utf-8'))
            with (out/'trials.csv').open(encoding='utf-8-sig') as stream:
                header=next(csv.reader(stream))
            self.assertTrue({'rail_exit_alpha_deg','rail_exit_wind_speed_ratio','launch_flags'}<=set(header))
            self.assertTrue((out/'landing.geojson').is_file())
            self.assertTrue((out/'map.html').is_file())

    def test_desktop_import_does_not_load_the_plotting_or_solver_libraries(self):
        startup = "import sys; import rocket.gui; print('matplotlib' in sys.modules, 'scipy' in sys.modules)"
        process = subprocess.run([sys.executable, '-c', startup], capture_output=True, text=True, check=True)
        self.assertEqual(process.stdout.strip(), 'False False')

    def test_source_notes_are_optional_and_excluded_from_exports(self):
        project = default_project()
        project['motor'].pop('source', None)
        project['structure'].pop('source', None)
        clean = run_project(project)
        project['motor']['source'] = 'LEGACY_MOTOR_SOURCE'
        project['structure']['source'] = 'LEGACY_STRUCTURE_SOURCE'
        old = run_project(project)
        self.assertEqual(clean['flight']['summary'], old['flight']['summary'])
        with tempfile.TemporaryDirectory() as d:
            export_report(old, d)
            for name in ('report.html', 'project.json', 'result.json'):
                contents = (Path(d)/name).read_text(encoding='utf-8')
                self.assertNotIn('数据来源', contents)
                self.assertNotIn('LEGACY_MOTOR_SOURCE', contents)
                self.assertNotIn('LEGACY_STRUCTURE_SOURCE', contents)
            self.assertEqual(load_project(Path(d)/'project.json'), clean['project'])

    def test_report_contains_real_snapshot_and_offline_assets(self):
        p = default_project()
        p['name'] = '<中文项目>'
        result = run_project(p)
        p['body']['diameter_m'] = 99  # Subsequent mutation must not alter this run.
        with tempfile.TemporaryDirectory() as d:
            path = export_report(result, d)
            text = path.read_text(encoding='utf-8')
            self.assertIn('&lt;中文项目&gt;', text)
            self.assertNotIn('<中文项目>', text)
            self.assertIn('flight.png', text)
            self.assertGreater((Path(d)/'flight.png').stat().st_size, 10000)
            saved = load_project(Path(d)/'project.json')
            self.assertEqual(saved['body']['diameter_m'], .05)
            again = run_project(saved)
            self.assertAlmostEqual(again['flight']['summary']['apogee_m'], result['flight']['summary']['apogee_m'])
            with open(Path(d)/'flight.csv', encoding='utf-8-sig', newline='') as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(float(rows[-1]['altitude_m']), 0)
            self.assertEqual(json.loads((Path(d)/'result.json').read_text(encoding='utf-8'))['flight']['status'], 'landed')


if __name__ == '__main__':
    unittest.main()
