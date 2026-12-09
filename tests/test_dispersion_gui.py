"""Tk integration for the independent Monte Carlo simulation window."""

import gc
import json
from pathlib import Path
import tempfile
import threading
from time import monotonic
import tkinter as tk
from tkinter import ttk
import unittest
from unittest.mock import patch
import weakref

from rocket.gui import App
from rocket.project import ProjectError


def _result(project, config, *, cancelled=False):
    row = {
        'index': 1, 'inputs': {'wind_east_m_s': 0.0}, 'valid': True,
        'status': 'landed', 'east_m': 3.0, 'north_m': 4.0, 'apogee_m': 20.0,
        'deployment_altitude_m': 19.0, 'flight_time_s': 10.0, 'max_mach': .1,
        'error': None,
    }
    return {
        'version': '1.3.0', 'created_at': '2026-12-07T00:00:00Z',
        'project': project, 'config': config, 'model': {},
        'trials': [row], 'completed': 1, 'requested': config['trials'],
        'cancelled': cancelled, 'elapsed_s': .1, 'workers': 1,
        'summary': {
            'counts': {'requested': config['trials'], 'completed': 1, 'valid_landings': 1,
                       'failed': 0, 'non_landed': 0, 'invalid_model': 0, 'no_deployment': 0},
            'center': {'east_m': 3.0, 'north_m': 4.0},
            'max_distance_m': 5.0, 'radius95_m': 5.0,
            'ellipse': {'center_east_m': 3.0, 'center_north_m': 4.0, 'semi_major_m': 0.0,
                        'semi_minor_m': 0.0, 'angle_deg': 0.0, 'coverage': 1.0,
                        'target': .95, 'rank': 0},
            'deployment': {'count': 1, 'mean_m': 19.0, 'std_m': 0.0, 'p05_m': 19.0,
                           'p50_m': 19.0, 'p95_m': 19.0, 'min_m': 19.0, 'max_m': 19.0},
            'risks': [], 'sensitivity': [],
        },
    }


class DispersionGuiTests(unittest.TestCase):
    def test_reading_default_configuration_is_pure_and_edits_mark_project(self):
        window=self.app.open_dispersion();self.root.update()
        self.assertFalse(self.app.dirty)
        window.get_config();self.app.get_project()
        self.assertFalse(self.app.dirty)
        window.variables['seed'].set('987')
        self.assertTrue(self.app.dirty)
        self.assertEqual(self.app.project['montecarlo']['seed'],987)

    def test_full_chinese_parameter_table_is_saved_with_project(self):
        window=self.app.open_dispersion();window._load_parameter_preset('zero')
        config=window.get_config();p=self.app.get_project()
        self.assertEqual(len(config['parameters']),15)
        self.assertTrue(all(row['sigma']==0 for row in config['parameters']))
        self.assertEqual(p['montecarlo'],config)
        self.assertEqual(config['attitude_mode'],'B')
        self.assertTrue(config['auto_stop'])
        window._set_config(config)
        self.assertEqual(window.get_config(),config)

    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.app = App(self.root)

    def tearDown(self):
        self.app.dirty = False
        self.app._close()
        self.app.preview_executor.shutdown(wait=True, cancel_futures=True)
        self.app.render_executor.shutdown(wait=True)
        self.app = self.root = None
        gc.collect()

    def wait_for(self, predicate, timeout=6):
        deadline = monotonic() + timeout
        job = None

        def check():
            nonlocal job
            job = None
            if predicate() or monotonic() >= deadline:
                self.root.quit()
            else:
                job = self.root.after(12, check)

        job = self.root.after(0, check)
        try:
            self.root.mainloop()
        finally:
            if job is not None:
                self.root.after_cancel(job)
        self.assertTrue(predicate(), 'Tk did not reach the expected state')

    def test_toolbar_reuses_the_owned_window_and_app_destroys_it(self):
        shell = self.root.winfo_children()[0]
        entries = [widget for row in shell.winfo_children() for widget in row.winfo_children()
                   if isinstance(widget, ttk.Button) and widget.cget('text') == '落点散布']
        self.assertEqual(len(entries), 1)
        entries[0].invoke()
        first = self.app.dispersion_window
        entries[0].invoke()
        self.assertIs(self.app.dispersion_window, first)
        first.close()
        self.app.open_dispersion()
        second = self.app.dispersion_window
        self.assertIsNot(second, first)
        self.app._close()
        self.assertTrue(second.closed)
        self.assertIsNone(self.app.dispersion_window)

    def test_config_files_round_trip_optional_coordinates_and_quoted_zone_names(self):
        window = self.app.open_dispersion()
        window.variables['trials'].set('42')
        window.variables['latitude_deg'].set('32.5')
        window.variables['longitude_deg'].set('120.75')
        window.risk_text.insert('1.0', '" 场地, 东区 ",1,-3.5,25')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'config.json'
            with patch('rocket.dispersion_ui.filedialog.asksaveasfilename', return_value=str(path)):
                window.save_config()
            data = json.loads(path.read_text(encoding='utf-8'))
            self.assertEqual(data['trials'], 42)
            self.assertEqual(data['latitude_deg'], 32.5)
            self.assertEqual(data['risk_zones'],
                             [{'name': ' 场地, 东区 ', 'east_m': 1.0, 'north_m': -3.5, 'radius_m': 25.0}])
            window.variables['trials'].set('2')
            window.risk_text.delete('1.0', 'end')
            with patch('rocket.dispersion_ui.filedialog.askopenfilename', return_value=str(path)):
                window.load_config()
            self.assertEqual(window.get_config(), data)

    def test_invalid_input_reports_field_and_does_not_start_a_run(self):
        window = self.app.open_dispersion()
        window.variables['trials'].set('1.5')
        with self.assertRaisesRegex(ProjectError, '次数'):
            window.get_config()
        with patch('rocket.dispersion_ui.messagebox.showerror') as show_error:
            window.run()
        self.assertIn('次数', show_error.call_args.args[1])
        self.assertIsNone(window.cancel_event)
        window.variables['trials'].set('1')
        window.risk_text.insert('1.0', '河边,50,20')
        with self.assertRaisesRegex(ProjectError, '风险区.*1'):
            window.get_config()

    def test_progress_and_cancellation_keep_completed_rows_and_export_run_snapshot(self):
        window = self.app.open_dispersion()
        window.variables['trials'].set('6')
        window.variables['seed'].set('37')
        self.app.variables['name'].set('试验原项目')

        def wait_for_cancel(project, config, cancel, progress):
            progress(1, 6)
            if not cancel.wait(10):
                raise RuntimeError('Coordinator did not receive cancellation')
            return _result(project, config, cancelled=True)

        with patch('rocket.dispersion.run_dispersion', wait_for_cancel):
            window.run()
            self.wait_for(lambda: float(window.progress['value']) == 1)
            self.assertEqual(float(window.progress['maximum']), 6)
            self.app.variables['name'].set('后续编辑')
            window.variables['seed'].set('72')
            window.cancel_button.invoke()
            self.wait_for(lambda: window.result is not None)

        self.assertEqual(window.result['completed'], 1)
        self.assertTrue(window.result['cancelled'])
        result_text = window.summary_text.get('1.0', 'end')
        self.assertIn('试验原项目', result_text)
        self.assertIn('37', result_text)
        self.assertIn('未完成 5', result_text)

        def export_snapshot(result, directory):
            target = Path(directory) / 'result.json'
            target.write_text(json.dumps(result, ensure_ascii=False), encoding='utf-8')
            return target

        with tempfile.TemporaryDirectory() as directory:
            with (patch('rocket.dispersion_ui.filedialog.askdirectory', return_value=directory),
                  patch('rocket.dispersion_report.export_dispersion', export_snapshot)):
                window.export()
                self.wait_for(lambda: window.export_future is None)
            saved = json.loads((Path(directory) / 'result.json').read_text(encoding='utf-8'))
            self.assertEqual(saved['project']['name'], '试验原项目')
            self.assertEqual(saved['config']['seed'], 37)
        self.assertIsNone(window.poll_job, 'Idle dispersion windows should not keep polling')

    def test_close_cancels_a_running_coordinator_and_releases_the_window(self):
        window = self.app.open_dispersion()
        started, cancelled, finish = threading.Event(), threading.Event(), threading.Event()
        workers = []

        def hold_worker(project, config, cancel, progress):
            workers.append(threading.current_thread())
            started.set()
            if cancel.wait(5):
                cancelled.set()
            finish.wait(5)
            return _result(project, config, cancelled=True)

        with patch('rocket.dispersion.run_dispersion', hold_worker):
            window.run()
            self.wait_for(started.is_set)
            self.app._close()
            self.assertIsNone(window.window)
            self.assertIsNone(window.poll_job)
            self.assertFalse(window.variables)
            reference = weakref.ref(window)
            del window
            try:
                gc.collect()
                self.assertIsNone(reference(), 'Coordinator still owns the closed Tk window')
                self.assertTrue(cancelled.wait(3))
            finally:
                retained = reference()
                finish.set()
                workers[0].join(timeout=10)
                self.assertFalse(workers[0].is_alive())
                del retained

    def test_three_plot_tabs_render_the_result_and_keep_its_snapshot_label(self):
        window = self.app.open_dispersion()
        window.variables['seed'].set('215')
        self.app.variables['name'].set('绘图快照')

        def completed_run(project, config, cancel, progress):
            return _result(project, config)

        with patch('rocket.dispersion.run_dispersion', completed_run):
            window.run()
            self.wait_for(lambda: window.result is not None)
        self.assertFalse(window.plots, 'Plot canvases should be created only when viewed')
        window.variables['seed'].set('999')
        for kind in ('dispersion_scatter', 'dispersion_deployment', 'dispersion_sensitivity'):
            window.result_tabs.select(window.plot_frames[kind])
            self.wait_for(lambda: kind in window.plots and window.plots[kind].presented is not None,
                          timeout=12)
            canvas = window.plots[kind]
            self.assertEqual(canvas.plot_renderer.kind, kind)
            self.assertTrue(canvas.figure.axes)
            from rocket import ui_style
            self.assertEqual(canvas.figure.axes[0].title.get_color(), ui_style.TEXT)
            home = canvas.toolbar._buttons['Home']
            from rocket import ui_style as ui
            expected=home._ntimage_alt if ui.IS_DARK else home._ntimage
            self.assertEqual(str(home.cget('image')), str(expected))
            self.assertIn('绘图快照', window.snapshot_label.cget('text'))
            self.assertIn('215', window.snapshot_label.cget('text'))
            self.assertNotIn('999', window.snapshot_label.cget('text'))

    def test_app_close_preserves_queued_export_without_retaining_the_window(self):
        window = self.app.open_dispersion()
        window._apply_result(_result(self.app.get_project(), window.get_config()))
        finish = threading.Event()
        self.app.render_executor.submit(finish.wait, 8)

        def export_snapshot(result, directory):
            report = Path(directory) / 'report.html'
            report.write_text(result['project']['name'], encoding='utf-8')
            return report

        with tempfile.TemporaryDirectory() as directory:
            try:
                with (patch('rocket.dispersion_ui.filedialog.askdirectory', return_value=directory),
                      patch('rocket.dispersion_report.export_dispersion', export_snapshot)):
                    window.export()
                exported = window.export_future
                self.app._close()
                reference = weakref.ref(window)
                del window
                gc.collect()
                self.assertIsNone(reference(), 'A queued export still owns the closed Tk window')
                self.assertFalse(exported.cancelled())
            finally:
                finish.set()
            target = exported.result(timeout=8)
            self.assertEqual(target.read_text(encoding='utf-8'), self.app.project['name'])
