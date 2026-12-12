import csv
import gc
from pathlib import Path
import tempfile
import tkinter as tk
import unittest
import weakref
from time import monotonic
from unittest.mock import patch

from rocket.gui import App
from rocket.calibration import fit_drag_scale,project_signature
from test_calibration import synthetic_record


class CalibrationGuiTests(unittest.TestCase):
    def test_applying_fit_preserves_later_montecarlo_settings(self):
        p=self.app.get_project();window=self.app.open_calibration()
        window.source_signature=project_signature(p)
        result=fit_drag_scale(p,synthetic_record(p),launch_time_s=2,altitude_offset_m=300)
        window.show_result(result)
        scatter=self.app.open_dispersion();scatter.variables['seed'].set('987')
        window.apply()
        self.assertEqual(self.app.get_project()['montecarlo']['seed'],987)
        self.assertEqual(scatter.variables['seed'].get(),'987')

    def test_closed_controller_releases_tk_objects_before_workers_finish(self):
        window=self.app.open_calibration()
        top=weakref.ref(window.window)
        variables=[weakref.ref(value) for value in window.variables.values()]
        window.close()
        self.assertIsNone(top())
        self.assertTrue(all(ref() is None for ref in variables))

    def setUp(self):
        self.root=tk.Tk();self.root.withdraw();self.app=App(self.root)

    def tearDown(self):
        window=self.app.calibration_window
        if window is not None:
            window.close();window.executor.shutdown(wait=True,cancel_futures=True)
        self.app.dirty=False;self.app._close()
        self.app.preview_executor.shutdown(wait=True,cancel_futures=True)
        self.app.render_executor.shutdown(wait=True)
        self.app=self.root=None;gc.collect()

    def wait_for(self,condition,timeout=15):
        # A tight update() loop competes with the Python fitter on slower
        # runners. Let Tk sleep between events while still servicing callbacks.
        deadline=monotonic()+timeout
        wake=tk.BooleanVar(master=self.root)
        while not condition() and monotonic()<deadline:
            self.root.after(12,wake.set,True)
            self.root.wait_variable(wake)
        self.assertTrue(condition(),'GUI background task did not finish')

    def test_csv_units_background_fit_and_apply_are_one_complete_flow(self):
        p=self.app.get_project();record=synthetic_record(p)
        window=self.app.open_calibration()
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'flight.csv'
            with path.open('w',encoding='utf-8-sig',newline='') as stream:
                writer=csv.writer(stream);writer.writerow(['clock','height_ft'])
                writer.writerows((s['time_s']*1000,s['altitude_m']/.3048) for s in record['samples'])
            window.load_path(path)
            for key,value in {'time_column':'clock','altitude_column':'height_ft','time_unit':'毫秒（ms）',
                              'launch_time':'2','altitude_offset':'300','median_window':'7',
                              'method':'加权曲线拟合','k_min':'0.2','k_max':'3'}.items():
                window.variables[key].set(value)
            heartbeat=[]
            self.root.after(1,lambda:heartbeat.append(True))
            window.run()
            self.wait_for(lambda:window.future is None and window.result is not None,timeout=30)
            self.assertTrue(heartbeat)
            self.assertAlmostEqual(window.result['calibration']['fitted_k'],1.35,delta=.015)
            window.apply()
            self.assertAlmostEqual(self.app.get_project()['body']['drag_scale'],1.35,delta=.015)
            self.assertIn('flight_calibration',self.app.get_project())
            self.assertTrue(self.app.dirty)
            window.close();window.executor.shutdown(wait=True,cancel_futures=True)
            path.unlink()
            restored=self.app.open_calibration()
            self.assertEqual(restored.variables['time_column'].get(),'clock')
            self.assertEqual(restored.variables['time_unit'].get(),'毫秒（ms）')
            self.assertEqual(restored.variables['altitude_unit'].get(),'英尺（ft）')
            self.assertEqual(float(restored.variables['launch_time'].get()),2.)
            self.assertEqual(float(restored.variables['altitude_offset'].get()),300.)
            self.assertEqual(restored.variables['median_window'].get(),'7')
            self.assertEqual(restored.variables['method'].get(),'加权曲线拟合')
            self.assertEqual(float(restored.variables['k_min'].get()),.2)
            self.assertEqual(float(restored.variables['k_max'].get()),3.)
            restored.preview()
            self.assertIn('采用点火时刻：2.000',restored.status.get())

    def test_changed_project_cannot_be_overwritten_by_an_old_fit(self):
        p=self.app.get_project();window=self.app.open_calibration()
        window.source_signature=project_signature(p)
        result=fit_drag_scale(p,synthetic_record(p),launch_time_s=2,altitude_offset_m=300)
        window.show_result(result)
        self.app.variables['body.drag_scale'].set('2')
        with patch('rocket.calibration_ui.messagebox.showerror') as error:
            window.apply()
        error.assert_called_once()
        self.assertEqual(self.app.get_project()['body']['drag_scale'],2.)

    def test_aerodynamic_and_saved_calibration_charts_render_in_main_results(self):
        p=self.app.get_project()
        result=fit_drag_scale(p,synthetic_record(p),launch_time_s=2,altitude_offset_m=300)
        self.root.deiconify();self.app.load_into_form(result['project']);self.app.apply_result(result)
        self.app.show_page('结果');self.root.update()
        for kind in ('aerodynamics','calibration'):
            self.app.plot_tabs.select(self.app.plot_frames[kind]);self.root.update()
            canvas=self.app._build_plot(kind)
            if canvas is None:
                canvas=next(c for c in self.app.canvases if c.plot_renderer.kind==kind)
            self.wait_for(lambda:canvas.presented is not None)
            self.assertEqual(len(canvas.figure.axes),2)
