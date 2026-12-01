import sys
import threading
import tkinter as tk
import unittest
from time import monotonic
from unittest.mock import patch
from matplotlib.figure import Figure
from rocket.project import default_project, ProjectError
from rocket.pipeline import run_project
from rocket.gui import App


class GuiTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.app = App(self.root)

    def tearDown(self):
        self.root.update_idletasks()
        self.app.dirty = False
        self.app._close()

    def wait_for(self, condition):
        deadline = monotonic() + 4

        def check():
            if condition() or monotonic() >= deadline:
                self.root.quit()
            else:
                self.root.after(12, check)

        self.root.after(0, check)
        self.root.mainloop()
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
        self.assertEqual(self.app.plots_built, {'flight'})
        self.app.plot_tabs.select(self.app.plot_frames['motor'])
        self.root.update()
        self.assertEqual(self.app.plots_built, {'flight', 'motor'})

    def test_hidden_results_build_no_curves_until_visible(self):
        self.root.deiconify()
        self.root.update()
        self.app.apply_result(run_project(self.app.get_project()))
        self.root.update()
        self.assertFalse(self.app.plots_built)

        self.app.show_page('结果')
        self.root.update()
        self.assertEqual(self.app.plots_built, {'flight'})

    def test_changing_workspace_does_not_run_pending_idle_callbacks_inline(self):
        completed = []
        self.root.after_idle(lambda: completed.append(True))
        self.app._workspace_changed()
        self.assertEqual(completed, [])
        self.root.update()
        self.assertEqual(completed, [True])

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


if __name__ == '__main__':
    unittest.main()
