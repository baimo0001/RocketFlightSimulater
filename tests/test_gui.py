import gc
import sys
import tempfile
import threading
import tkinter as tk
import unittest
from statistics import median
from time import monotonic
from unittest.mock import patch
from matplotlib.figure import Figure
from rocket.project import default_project, ProjectError
from rocket.pipeline import run_project
from rocket.gui import App


class GuiTests(unittest.TestCase):
    def test_backend_waits_for_map_and_schedules_once(self):
        with patch.object(self.app,'warm_plot_backend') as warm:
            self.app.schedule_warmup()
            first = self.app.backend_job
            self.app.schedule_warmup()
            self.assertEqual(self.app.backend_job,first)
            self.root.update_idletasks()
            warm.assert_not_called()
            self.root.deiconify()
            limit = monotonic()+3.
            while not warm.called and monotonic()<limit:
                self.root.update()
            warm.assert_called_once_with()
            self.assertIsNone(self.app.backend_job)

    def test_results_and_preflight_expose_angle_and_launch_warnings(self):
        from tools.validate_3d import wind_project
        p=wind_project(2.,8.);p['attitude']['mode']='B'
        self.app.load_into_form(p)
        self.app.apply_result(run_project(p))
        self.assertIn('模型敏感度提示',self.app.results_banner.get())
        self.assertTrue(self.app.result['flight']['assessment']['model_valid'])
        text=self.app.result_text.get('1.0','end')
        self.assertRegex(text,r'离轨攻角：34\.56')
        self.assertRegex(text,r'安全 · 提示 · 离轨速度 11\.61')
        self.assertIn('标准与兼容模式 · 提示',text)
        self.assertIn('线性与参考气动阻尼 · 未触发',text)
        self.assertNotIn('召回率',text)
        self.assertNotIn('二维落点差异概率',text)
        self.assertTrue(self.app.result_text.tag_ranges('diagnostic_warning'))
        with patch('rocket.gui.messagebox.showwarning') as warning:
            self.app.check()
            self.assertTrue(warning.called)
            self.assertIn('仅检查至离轨',warning.call_args.args[1])

    def test_ork_import_shows_compatibility_and_retains_offline_source(self):
        from pathlib import Path
        from rocket.launch_tools_ui import open_ork
        fixture=Path(__file__).parent/'fixtures/ork/baseline.ork'
        engine=fixture.parent/'baseline/NebulaFixture.eng'
        with patch('rocket.launch_tools_ui.filedialog.askopenfilename',side_effect=[str(fixture),str(engine)]), \
             patch('rocket.launch_tools_ui.messagebox.showinfo') as report:
            open_ork(self.app)
        self.assertIn('兼容性覆盖评分',report.call_args.args[1])
        self.assertIn('reference',self.app.get_project()['ork_import'])
        self.assertEqual(self.app.get_project()['attitude']['mode'],'B')
        self.assertTrue(self.app.dirty)

    def test_site_rules_editor_applies_and_both_analysis_plots_render(self):
        from pathlib import Path
        from tkinter import ttk
        from rocket.launch_tools_ui import edit_site_rules
        editor=edit_site_rules(self.app)
        def descendants(widget):
            for child in widget.winfo_children():
                yield child
                yield from descendants(child)
        name=next(w for w in descendants(editor) if isinstance(w,ttk.Entry))
        name.delete(0,'end');name.insert(0,'GUI测试场地')
        next(w for w in descendants(editor) if isinstance(w,ttk.Button) and w.cget('text')=='应用到项目').invoke()
        self.assertEqual(self.app.get_project()['site_rules']['name'],'GUI测试场地')
        from rocket.ork_import import import_ork
        root=Path(__file__).parent/'fixtures/ork'
        p=import_ork(root/'baseline.ork',motor_directories=[root/'baseline'])['project']
        self.app.load_into_form(p)
        for mode in ('ork','wind'):
            analysis=self.app.open_analysis(mode)
            if mode=='wind':
                analysis.settings['upper_m_s'].set('2');analysis.settings['workers'].set('1')
            analysis.run()
            self.wait_for(lambda:analysis.future is None,timeout=30)
            self.assertIsNotNone(analysis.result)
            self.wait_for(lambda:analysis.canvas and analysis.canvas.presented is not None,timeout=15)
            self.assertTrue(analysis.text.get('1.0','end').strip())
            analysis.close();analysis.close()

    def test_warning_results_leave_plot_space_at_minimum_window_size(self):
        from tools.validate_3d import wind_project
        self.root.geometry('1000x650+20+20')
        self.root.deiconify()
        self.app.show_page('结果')
        p=wind_project(2.,8.);p['attitude']['mode']='B'
        self.app.apply_result(run_project(p))
        self.root.update()
        self.assertIn('模型越界',self.app.results_banner.get())
        self.assertTrue(self.app.canvases)
        canvas=self.app.canvases[0]
        widget=canvas.get_tk_widget()
        self.assertTrue(widget.winfo_ismapped())
        self.assertGreater(widget.winfo_width(),100)
        self.assertGreater(widget.winfo_height(),20)
        self.wait_for(lambda: canvas.presented is not None)

    def test_three_dimensional_inputs_survive_form_and_project_roundtrip(self):
        from rocket.project import save_project,load_project
        self.app.variables['attitude.mode'].set('B 档 · 五自由度')
        self.app.variables['wind.mode'].set('高空风表插值')
        self.app.variables['recovery.main.enabled'].set(True)
        self.app.variables['body.drag_scale_std'].set('.04')
        self.app.wind_table_text.insert('1.0','0, 1, -2\n100, 3, -4')
        p=self.app.get_project()
        self.assertEqual(p['attitude']['mode'],'B')
        self.assertEqual(p['wind']['table'],[[0.,1.,-2.],[100.,3.,-4.]])
        self.assertTrue(p['recovery']['main']['enabled'])
        self.assertEqual(p['body']['drag_scale_std'],.04)
        self.assertEqual(p['body']['parts'][0]['length_m'],.18)
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            from pathlib import Path
            path=Path(directory)/'project.json';save_project(p,path)
            self.app.load_into_form(load_project(path))
            restored=self.app.get_project()
            for key in ('wind','attitude','recovery'):self.assertEqual(restored[key],p[key])

    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.app = App(self.root)

    def tearDown(self):
        if self.app is not None:
            if not self.app.closed:
                self.root.update_idletasks()
                self.app.dirty = False
                self.app._close()
            self.app.preview_executor.shutdown(wait=True, cancel_futures=True)
            self.app.render_executor.shutdown(wait=True)
        # Each test creates a new Tcl interpreter. Collect its Python cycles
        # on the owning thread before the next test can start drawing workers.
        self.app = self.root = None
        gc.collect()

    def wait_for(self, condition, timeout=4):
        deadline = monotonic() + timeout
        job = None

        def check():
            nonlocal job
            job = None
            if condition() or monotonic() >= deadline:
                self.root.quit()
            else:
                job = self.root.after(12, check)

        job = self.root.after(0, check)
        try:
            self.root.mainloop()
        finally:
            if job is not None:
                self.root.after_cancel(job)
        self.assertTrue(condition(), 'The Tk callback did not complete in time')

    def test_unit_conversion_and_stale_result(self):
        p = self.app.get_project()
        self.assertAlmostEqual(p['body']['diameter_m'], .05)
        self.assertAlmostEqual(p['structure']['bolt_effective_area_m2'], 8e-6)
        self.app.apply_result(run_project(p))
        self.assertFalse(self.app.stale)
        self.app.variables['body.diameter_m'].set('60')
        self.assertTrue(self.app.stale)
        self.assertIn('disabled', self.app.export_button.state())
        self.assertAlmostEqual(self.app.get_project()['body']['diameter_m'], .06)

    def test_larger_text_keeps_aerodynamic_fields_and_run_action_reachable(self):
        from tkinter import font
        from rocket import ui_style as ui

        self.root.geometry('1000x650+20+20');self.root.deiconify()
        self.app.text_scale.set(2.);self.app._change_text_scale()
        self.app.show_page('箭体');self.root.update()
        self.assertEqual(font.nametofont(ui.BODY_FONT,root=self.root).actual('size'),26)
        field=self.app.fields['body.launch_lug_length_m'][-1]
        field.event_generate('<FocusIn>');self.root.update()
        inner=field.master
        while inner not in self.app.scrollers:
            inner=inner.master
        canvas=self.app.scrollers[inner]
        self.assertTrue(field.winfo_ismapped())
        self.assertGreaterEqual(field.winfo_rooty(),canvas.winfo_rooty())
        self.assertLessEqual(field.winfo_rooty()+field.winfo_height(),
                             canvas.winfo_rooty()+canvas.winfo_height()+2)
        run=self.app.run_button
        self.assertTrue(run.winfo_ismapped())
        self.assertLessEqual(run.winfo_rootx()+run.winfo_width(),
                             self.root.winfo_rootx()+self.root.winfo_width())
        self.app.variables['body.launch_lug_length_m'].set('25')
        self.assertAlmostEqual(self.app.get_project()['body']['launch_lug_length_m'],.025)

    def test_text_edits_invalidate_results_and_bad_fields_explain_path(self):
        self.app.apply_result(run_project(self.app.get_project()))
        self.app.parts_text.insert('end', '\n坏数据')
        self.app.parts_text.edit_modified(True)
        self.root.update()
        self.assertTrue(self.app.stale)
        with self.assertRaises(ProjectError):
            self.app.get_project()
        self.app.load_into_form(default_project())
        self.app.variables['body.diameter_m'].set('abc')
        with self.assertRaisesRegex(ProjectError, '直径'):
            self.app.get_project()

    def test_loading_another_project_clears_prior_results(self):
        self.app.apply_result(run_project(self.app.get_project()))
        p = default_project()
        p['name'] = '另一个项目'
        self.app.load_into_form(p)
        self.assertTrue(self.app.result is None)
        self.assertNotIn('已落地', self.app.result_text.get('1.0','end'))
        self.assertNotIn('246', self.app.overview_text.get())
        self.assertEqual(len(self.app.event_tree.get_children()), 0)

    def test_unsaved_edits_can_cancel_new_project(self):
        self.app.variables['name'].set('未保存参数')
        with patch('rocket.gui.messagebox.askyesnocancel', return_value=None) as question:
            self.app.new_project()
        question.assert_called_once()
        self.assertEqual(self.app.variables['name'].get(), '未保存参数')

    def test_new_project_visibly_resets_the_workspace(self):
        from pathlib import Path
        self.app.filepath = Path('旧项目.json')
        self.app.apply_result(run_project(self.app.get_project()))
        self.app.new_project()
        self.assertIsNone(self.app.filepath)
        self.assertIsNone(self.app.result)
        self.assertEqual(self.app.variables['name'].get(), '未命名火箭项目')
        self.assertIn('未保存的新项目', self.root.title())
        self.assertIn('已新建项目', self.app.status.get())
        self.assertFalse(self.app.dirty)

    def test_new_project_while_busy_explains_why(self):
        self.app.busy = True
        self.app.new_project()
        self.assertIn('仿真计算中', self.app.status.get())
        self.app.busy = False

    def test_plots_are_built_lazily_per_tab(self):
        self.root.deiconify()
        self.app.show_page('结果')
        self.root.update()
        self.app.apply_result(run_project(self.app.get_project()))
        self.root.update()
        self.assertIn('flight', self.app.plots_built)
        self.assertNotIn('stability', self.app.plots_built)
        self.app.plot_tabs.select(self.app.plot_frames['motor'])
        self.root.update()
        self.assertEqual(self.app.plots_built, {'flight', 'motor'})

    def test_first_motor_tab_uses_a_completed_background_frame(self):
        self.root.deiconify()
        self.app.show_page('结果')
        self.app.apply_result(run_project(self.app.get_project()))
        self.root.update()

        def motor_frame():
            return next((canvas for canvas in self.app.canvases
                         if canvas.plot_renderer.kind == 'motor' and canvas.presented is not None), None)

        self.wait_for(lambda: motor_frame() is not None)
        canvas = motor_frame()
        self.assertEqual(self.app.plot_tabs.select(), str(self.app.plot_frames['flight']))
        image_item = canvas.get_tk_widget().find_all()[0]
        prepared_image = canvas.get_tk_widget().itemcget(image_item, 'image')
        self.app.plot_tabs.select(self.app.plot_frames['motor'])
        self.root.update()
        self.assertTrue(canvas.get_tk_widget().winfo_ismapped())
        self.assertEqual(canvas.get_tk_widget().itemcget(image_item, 'image'), prepared_image)
        self.assertIsNone(canvas.loading)
        self.assertEqual(canvas.presented.width, canvas.get_tk_widget().winfo_width())
        self.assertEqual(canvas.presented.height, canvas.get_tk_widget().winfo_height())

    def test_new_results_replace_the_prepared_motor_curve(self):
        self.root.deiconify()
        self.app.show_page('结果')
        result = run_project(self.app.get_project())
        self.app.apply_result(result)
        self.root.update()

        def motor_frame():
            return next((canvas for canvas in self.app.canvases
                         if canvas.plot_renderer.kind == 'motor' and canvas.presented is not None), None)

        self.wait_for(lambda: motor_frame() is not None)
        previous = motor_frame()
        project = default_project()
        project['motor']['curve'] = [[0, 0], [.1, 30], [1, 0]]
        updated = run_project(project)
        self.app.apply_result(updated)
        self.wait_for(lambda: motor_frame() is not None)
        canvas = motor_frame()
        self.assertIsNot(canvas, previous)
        self.assertTrue(previous.closed)
        self.assertEqual(list(canvas.figure.axes[0].lines[0].get_ydata()), [0, 30, 0])

    def test_hidden_motor_frame_tracks_window_resizes_before_first_open(self):
        self.root.deiconify()
        self.app.show_page('结果')
        self.app.apply_result(run_project(self.app.get_project()))

        def motor_frame():
            return next((canvas for canvas in self.app.canvases
                         if canvas.plot_renderer.kind == 'motor' and canvas.presented), None)

        self.wait_for(lambda: motor_frame() is not None)
        motor = motor_frame()
        previous = motor.presented
        # Small CI desktops may open at the application's minimum width;
        # shrinking then gets clamped by Tk and performs no resize at all.
        self.root.geometry(f'{self.root.winfo_width() + 80}x{self.root.winfo_height()}')
        self.wait_for(lambda: motor.presented.width != previous.width)
        self.assertEqual(self.app.plot_tabs.select(), str(self.app.plot_frames['flight']))
        photo = motor._tkphoto
        self.app.plot_tabs.select(self.app.plot_frames['motor'])
        self.root.update()
        self.assertIs(motor._tkphoto, photo)
        self.assertEqual(motor.presented.width, motor.get_tk_widget().winfo_width())
        self.assertEqual(motor.presented.height, motor.get_tk_widget().winfo_height())

    def test_hidden_flight_page_stops_motor_preload_retries(self):
        self.root.deiconify()
        self.app.show_page('结果')
        self.app.apply_result(run_project(self.app.get_project()))
        self.wait_for(lambda: bool(self.app.canvases) and self.app.canvases[0].presented is not None)
        flight = self.app.canvases[0]
        flight.figure.axes[0].set_xlim(1, 4)
        flight.draw()
        self.app.show_page('发动机')
        self.wait_for(lambda: flight.render_future is None)
        self.wait_for(lambda: self.app.motor_preload_job is None)

    def test_replaced_plots_release_tk_resources_on_the_tk_thread(self):
        from contextlib import ExitStack
        from tkinter import font
        from PIL import ImageTk

        self.root.deiconify()
        self.app.show_page('结果')
        self.app.apply_result(run_project(self.app.get_project()))
        self.wait_for(lambda: any(canvas.plot_renderer.kind == 'motor' and canvas.presented
                                 for canvas in self.app.canvases))
        gc.collect()
        main_thread = threading.get_ident()
        off_thread = []

        def record_finalizer(original):
            def finalize(resource):
                if threading.get_ident() != main_thread:
                    off_thread.append(type(resource).__name__)
                else:
                    original(resource)
            return finalize

        enabled = gc.isenabled()
        gc.disable()
        try:
            with ExitStack() as stack:
                for owner in (ImageTk.PhotoImage, tk.Image, tk.Variable, font.Font):
                    stack.enter_context(patch.object(owner, '__del__', record_finalizer(owner.__del__)))
                self.app.clear_results()
                self.app.render_executor.submit(gc.collect).result(timeout=5)
            self.assertEqual(off_thread, [])
        finally:
            if enabled:
                gc.enable()
            gc.collect()

    def test_confirmed_report_finishes_when_closed_behind_a_plot_job(self):
        from pathlib import Path

        self.app.apply_result(run_project(self.app.get_project()))
        finish = threading.Event()
        self.app.render_executor.submit(finish.wait, 5)
        with tempfile.TemporaryDirectory() as directory:
            try:
                self.app._start_report(Path(directory))
                exported = self.app.export_future
                self.app._close()
                self.assertFalse(exported.cancelled(), 'Closing cancelled an explicitly requested report')
            finally:
                finish.set()
            exported.result(timeout=10)
            self.assertTrue((Path(directory) / 'report.html').is_file())

    def test_closed_application_is_released_before_solver_worker_finishes(self):
        import weakref

        result = run_project(self.app.get_project())
        started, finish = threading.Event(), threading.Event()
        workers = []

        def blocked_solver(project, cancel, **kwargs):
            workers.append(threading.current_thread())
            started.set()
            finish.wait(5)
            return result

        with patch('rocket.pipeline.run_project', blocked_solver):
            self.app.run()
            self.wait_for(started.is_set)
            self.app._close()
            closed_app = weakref.ref(self.app)
            self.app = None
            try:
                gc.collect()
                self.assertIsNone(closed_app(), 'A solver worker still owns the closed Tk application')
            finally:
                # Keep a failing implementation alive until the worker stops,
                # so this regression itself never finalizes Tcl on that worker.
                retained = closed_app()
                finish.set()
                workers[0].join(timeout=10)
                self.assertFalse(workers[0].is_alive())

    def test_package_smoke_exports_the_visible_flight_chart(self):
        from pathlib import Path

        self.root.deiconify()
        with tempfile.TemporaryDirectory() as directory:
            self.app.start_smoke_test(directory, screenshots=False)
            self.wait_for(lambda: self.app.closed, timeout=15)
            output = Path(directory)
            self.assertFalse((output / 'error.txt').exists())
            self.assertIn('高度 / m', (output / 'curve.svg').read_text(encoding='utf-8'))
            self.assertTrue((output/'report'/'aerodynamics.png').is_file())
            self.assertIn('cd_effective',(output/'report'/'aerodynamics.csv').read_text(encoding='utf-8-sig'))

    def test_hidden_results_build_no_curves_until_visible(self):
        self.root.deiconify()
        self.root.update()
        self.app.apply_result(run_project(self.app.get_project()))
        self.root.update()
        self.assertFalse(self.app.plots_built)

        self.app.show_page('结果')
        self.root.update()
        self.assertIn('flight', self.app.plots_built)
        self.assertNotIn('stability', self.app.plots_built)

    def test_changing_workspace_does_not_run_pending_idle_callbacks_inline(self):
        completed = []
        self.root.after_idle(lambda: completed.append(True))
        self.app._workspace_changed()
        self.assertEqual(completed, [])
        self.root.update()
        self.assertEqual(completed, [True])

    def test_opening_a_component_defers_layout_and_field_focus(self):
        self.root.deiconify()
        self.root.update()
        completed = []
        self.root.after_idle(lambda: completed.append(True))
        self.app.open_component('fins')
        self.assertEqual(completed, [])
        self.root.update()
        self.assertEqual(completed, [True])
        self.assertEqual(self.root.focus_lastfor(), self.app.fields['body.fin_root_m'][-1])

    def test_scroll_page_reuses_its_tk_callback_across_pointer_entries(self):
        self.root.deiconify()
        self.app.open_component('fins')
        self.root.update()
        inner = self.app.fields['body.fin_root_m'][-1].master.master
        host = self.app.scrollers[inner].master

        def wheel_commands():
            return {name for name in self.root.tk.call('info', 'commands') if str(name).endswith('wheel')}

        before = wheel_commands()
        for _ in range(10):
            host.event_generate('<Enter>')
            host.event_generate('<Leave>', rootx=0, rooty=0)
        self.assertEqual(wheel_commands(), before, 'Pointer entries leaked Tcl scroll callbacks')

    def test_resize_burst_coalesces_schematic_redraws(self):
        self.root.deiconify()
        self.root.update()
        # The first marker can appear before the debounced initial form update
        # on fast Cocoa Tk. Wait for that unrelated preview work to settle so
        # this test counts only the synthetic resize burst below.
        self.wait_for(lambda: '起飞质量' in self.app.overview_text.get()
                      and self.app.preview_job is None and self.app.preview_future is None
                      and self.app.schematic_job is None and self.app.layout_job is None)
        canvas = self.app.schematic
        with patch.object(self.app, 'draw_schematic', wraps=self.app.draw_schematic) as draw:
            for width in range(1000, 1100, 10):
                canvas.event_generate('<Configure>', width=width, height=300, when='tail')
            self.wait_for(lambda: draw.call_count > 0)
            self.assertEqual(draw.call_count, 1)
        self.assertTrue(canvas.find_withtag('nose'))

    def test_preview_calculation_runs_outside_the_tk_thread(self):
        from rocket.analysis import analyze

        threads = []

        def record_thread(*args, **kwargs):
            threads.append(threading.get_ident())
            return analyze(*args, **kwargs)

        with patch('rocket.analysis.analyze', record_thread):
            self.root.deiconify()
            # The first paint can finish before the debounced form refresh.
            # Wait for the preview of the current project, not a transient label.
            self.wait_for(lambda: self.app.preview_job is None
                          and self.app.preview_future is None
                          and self.app.preview_project is self.app.project
                          and self.app.schematic_job is None
                          and '起飞质量' in self.app.overview_text.get())
        self.assertTrue(threads)
        self.assertNotIn(threading.get_ident(), threads)

    def test_profile_and_contraction_fields_round_trip_and_render(self):
        p=default_project()
        p['body'].update(nose_shape='ellipsoid',transition_length_m=.04,aft_diameter_m=.04)
        self.app.load_into_form(p)
        self.root.deiconify()
        self.wait_for(lambda: bool(self.app.schematic.find_withtag('transition')))
        saved=self.app.get_project()
        self.assertEqual(saved['body']['nose_shape'],'ellipsoid')
        self.assertEqual(saved['body']['transition_length_m'],.04)
        self.assertEqual(saved['body']['aft_diameter_m'],.04)
        self.assertIsNone(saved['body']['transition_position_m'])
        self.assertGreater(len(self.app.schematic.coords(self.app.schematic.find_withtag('nose')[0])),6)

    def test_plot_canvas_defers_repeated_resize_events(self):
        self.root.deiconify()
        self.app.show_page('结果')
        self.app.apply_result(run_project(self.app.get_project()))
        self.root.update()
        canvas = self.app.canvases[0]
        self.wait_for(lambda: canvas.presented is not None)
        widget = canvas.get_tk_widget()
        previous_size = canvas.get_width_height(physical=True)

        for width in (420, 430, 440):
            widget.event_generate('<Configure>', width=width, height=300)
        self.assertEqual(canvas.get_width_height(physical=True), previous_size)

    def test_curve_is_drawn_outside_the_tk_thread(self):
        self.root.deiconify()
        self.app.show_page('结果')
        self.root.update()
        self.app.apply_result(run_project(self.app.get_project()))
        tk_thread = threading.get_ident()
        draw_threads = []
        draw = Figure.draw

        def record_thread(figure, renderer):
            draw(figure, renderer)
            draw_threads.append(threading.get_ident())

        with patch.object(Figure, 'draw', record_thread):
            self.wait_for(lambda: bool(self.app.canvases) and self.app.canvases[0].presented is not None)
        self.assertTrue(draw_threads)
        self.assertNotIn(tk_thread, draw_threads)

    def test_previous_frame_stays_visible_during_background_resize(self):
        self.root.deiconify()
        self.app.show_page('结果')
        self.app.apply_result(run_project(self.app.get_project()))
        self.root.update()
        canvas = self.app.canvases[0]
        self.wait_for(lambda: canvas.presented is not None and canvas.render_future is None
                      and canvas.resize_job is None)
        previous = canvas.presented
        widget = canvas.get_tk_widget()
        image_item = widget.find_all()[0]
        previous_image = widget.itemcget(image_item, 'image')
        started, finish = threading.Event(), threading.Event()
        draw = Figure.draw

        def held_draw(figure, renderer):
            started.set()
            finish.wait(3)
            draw(figure, renderer)

        with patch.object(Figure, 'draw', held_draw):
            try:
                self.root.geometry(f'{self.root.winfo_width() + 60}x{self.root.winfo_height()}')
                self.wait_for(started.is_set)
                self.assertFalse(finish.is_set())
                self.assertEqual(widget.itemcget(image_item, 'image'), previous_image)
                self.assertEqual(canvas.presented, previous)
            finally:
                finish.set()
            self.wait_for(lambda: canvas.presented != previous)

        self.assertNotEqual(widget.itemcget(image_item, 'image'), previous_image)
        self.assertEqual(canvas.presented.width, widget.winfo_width())

    def test_rendered_figure_preserves_display_dpi(self):
        self.root.tk.call('tk', 'scaling', 2.0)
        self.root.deiconify()
        self.app.show_page('结果')
        self.app.apply_result(run_project(self.app.get_project()))
        self.root.update()
        canvas = self.app.canvases[0]
        canvas._set_device_pixel_ratio(1.5)
        canvas.draw()
        self.wait_for(lambda: canvas.presented is not None and canvas.presented.dpi == 150)
        self.assertEqual(canvas.figure.dpi, 150)
        self.wait_for(lambda: any(c.plot_renderer.kind == 'motor' and c.presented is not None
                                 for c in self.app.canvases))
        motor = next(c for c in self.app.canvases if c.plot_renderer.kind == 'motor')
        self.assertEqual(motor.presented.dpi, 150)
        self.assertEqual(motor.device_pixel_ratio, 1.5)
        if sys.platform == 'win32':
            self.root.tk.call('tk', 'scaling', 96 / 72)
        self.app.plot_tabs.select(self.app.plot_frames['motor'])
        self.root.update()
        ratio = round(float(self.root.tk.call('tk', 'scaling')) / (96 / 72), 2) if sys.platform == 'win32' else 1.5
        self.wait_for(lambda: motor.presented.dpi == 100 * ratio)
        self.assertEqual(motor.device_pixel_ratio, ratio)

    def test_toolbar_history_updates_the_rendered_view(self):
        self.root.deiconify()
        self.app.show_page('结果')
        self.app.apply_result(run_project(self.app.get_project()))
        self.root.update()
        canvas = self.app.canvases[0]
        self.wait_for(lambda: canvas.presented is not None)
        axis = canvas.figure.axes[0]
        original = axis.get_xlim()
        canvas.toolbar.push_current()
        axis.set_xlim(1, 4)
        canvas.toolbar.push_current()
        canvas.draw_idle()
        self.wait_for(lambda: canvas.presented.limits[0]['xlim'] == (1, 4))
        canvas.toolbar.back()
        self.wait_for(lambda: canvas.presented.limits[0]['xlim'] == original)

    @unittest.skipUnless(sys.platform == 'win32', 'Windows only')
    def test_repaint_does_not_enable_composited_window_style(self):
        import ctypes
        self.root.deiconify(); self.root.update()
        self.app.repaint_window()
        user32 = ctypes.windll.user32
        window = user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
        self.assertFalse(user32.GetWindowLongW(window, -20) & 0x02000000)

    def test_component_shortcut_selects_and_opens_the_matching_inspector(self):
        self.app.open_component('fins')
        self.assertEqual(self.app.component_tree.selection(), ('fins',))
        self.assertEqual(self.app.current_page, '箭体')
        self.assertEqual(self.app.page_title.cget('text'), '梯形尾翼')
        self.app.open_component('recovery')
        self.assertEqual(self.app.main_tabs.select(), str(self.app.simulation_tab))
        self.assertEqual(self.app.sim_tabs.select(), str(self.app.pages['发射']))


class ThemeTests(unittest.TestCase):
    def setUp(self):
        from rocket.ui_style import configure_theme
        from tkinter import ttk

        self.root = tk.Tk()
        self.root.geometry('1000x500+30+30')
        configure_theme(self.root)
        self.style = ttk.Style(self.root)
        self.notebook = ttk.Notebook(self.root, style='Workspace.TNotebook')
        self.notebook.pack(fill='both', expand=True)
        for name in ('Rocket design', 'Motor settings', 'Flight simulation'):
            self.notebook.add(ttk.Frame(self.notebook), text=name)
        nested = ttk.Notebook(self.notebook.nametowidget(self.notebook.tabs()[0]))
        nested.pack(fill='both', expand=True)
        for name in ('Flight', 'Motor', 'Stability', 'Structure'):
            nested.add(ttk.Frame(nested), text=name)
        self.root.update()

    def tearDown(self):
        self.root.destroy()
        self.notebook = self.style = self.root = None
        gc.collect()

    def test_tab_background_keeps_content_sized_labels_and_selection(self):
        from tkinter import font

        label_font = font.Font(self.root, font=self.style.lookup('Workspace.TNotebook.Tab', 'font'))
        label_width = sum(label_font.measure(self.notebook.tab(tab, 'text'))
                          for tab in self.notebook.tabs())
        # Background resources must not impose their pixel dimensions on tabs.
        self.assertLess(self.notebook.winfo_reqwidth(), label_width + 3 * 60)
        nested_font = font.Font(self.root, font=self.style.lookup('TNotebook.Tab', 'font'))
        self.assertLess(self.notebook.winfo_reqheight(),
                        label_font.metrics('linespace') + nested_font.metrics('linespace') + 60)
        for tab in self.notebook.tabs():
            self.notebook.select(tab)
            self.root.update()
            self.assertEqual(self.notebook.select(), tab)
            self.assertTrue(self.notebook.nametowidget(tab).winfo_ismapped())

    @unittest.skipUnless(sys.platform == 'win32', 'Windows native paint regression')
    def test_notebook_repaint_cost_stays_close_to_native_tk(self):
        layout = self.style.layout('TNotebook.Tab')
        native = [('Notebook.tab', {'sticky': 'nsew', 'children': layout[0][1]['children']})]
        samples = {'app': [], 'native': []}
        # Use a relative budget with an absolute allowance: this catches the
        # thousands of image tiles without relying on a particular CPU speed.
        for _ in range(3):
            for name, selected_layout in (('app', layout), ('native', native)):
                self.style.layout('TNotebook.Tab', selected_layout)
                self.root.update()
                start = monotonic()
                for width in (980, 1020, 1000):
                    self.root.geometry(f'{width}x500+30+30')
                    self.root.update()
                samples[name].append(monotonic() - start)
        self.assertLess(median(samples['app']), 6 * median(samples['native']) + .030,
                        f'Notebook repaint is blocking the event loop: {samples}')


if __name__ == '__main__':
    unittest.main()
