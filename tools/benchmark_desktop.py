"""Measure a real Tk desktop in a fresh process, returning one JSON record.

Run `python -m tools.benchmark_desktop startup` or `interaction` from a checkout.
For comparisons, invoke this same file from each checkout with PYTHONPATH set
to that checkout. Run sequentially on an otherwise idle desktop, alternating
the version order; keep at least seven samples per scenario and version.
"""

import json
import sys
from statistics import median
from time import perf_counter


def startup():
    started = perf_counter()
    import tkinter as tk
    import app
    from rocket import __version__

    create = tk.Tk
    elapsed = None

    def create_window():
        root = create()
        deadline = started + 12

        def visible():
            nonlocal elapsed
            if root.winfo_viewable() and float(root.attributes('-alpha')) >= .99:
                elapsed = (perf_counter() - started) * 1000
                root.tk.call(root.protocol('WM_DELETE_WINDOW'))
            elif perf_counter() < deadline:
                root.after(5, visible)
            else:
                root.destroy()

        root.after(0, visible)
        return root

    tk.Tk = create_window
    sys.argv = [sys.argv[0]]
    if app.main() or elapsed is None:
        raise SystemExit('The application did not become visible')
    return {'version': __version__, 'startup_ms': elapsed}


def interaction():
    import tkinter as tk
    from rocket import __version__
    from rocket.gui import App

    # Match app.main: DPI virtualisation changes native image paint cost and
    # can hide the worst stalls on high-DPI Windows displays.
    if sys.platform == 'win32':
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError, OSError):
            pass
    root = tk.Tk()
    if sys.platform == 'win32':
        root.attributes('-alpha', 0)
    app = App(root)
    if hasattr(app, 'schedule_warmup'):
        app.schedule_warmup()
    elif hasattr(app, 'warm_plot_backend'):
        app.backend_job = root.after(150, app.warm_plot_backend)
    geometry = '1220x790+38+42'
    root.geometry(geometry)
    if sys.platform == 'win32':
        root.update_idletasks()
        root.attributes('-alpha', 1)
    scaling = float(root.tk.call('tk', 'scaling'))
    errors = []
    draw_times = []
    draw = app.draw_schematic

    def track_draw():
        start = perf_counter()
        draw()
        draw_times.append((perf_counter() - start) * 1000)

    app.draw_schematic = track_draw

    def failed(_kind, value, _traceback):
        errors.append(str(value))
        root.quit()

    root.report_callback_exception = failed

    def spin(duration):
        root.after(duration, root.quit)
        root.mainloop()
        if errors:
            raise AssertionError(errors)

    def wait(condition):
        deadline = perf_counter() + 10

        def poll():
            if condition() or perf_counter() >= deadline:
                root.quit()
            else:
                root.after(4, poll)

        root.after(0, poll)
        root.mainloop()
        if errors or not condition():
            raise AssertionError(errors or ['A visible frame did not arrive'])

    def heartbeat(action, duration):
        last = perf_counter()
        gaps = []

        def beat():
            nonlocal last, job
            now = perf_counter()
            gaps.append((now - last) * 1000)
            last = now
            job = root.after(10, beat)

        job = root.after(10, beat)
        try:
            action()
            spin(duration)
        finally:
            root.after_cancel(job)
        return max(gaps)

    def resize():
        for index in range(15):
            size = f'{1150 + index * 8}x{720 + index * 4}+38+42'
            root.after(index * 26, root.geometry, size)

    def switch():
        for index, tab in enumerate((app.motor_tab, app.simulation_tab, app.design_tab) * 4):
            root.after(index * 70, app.main_tabs.select, tab)

    def ready(kind):
        for canvas in app.canvases:
            if canvas.plot_renderer.kind != kind or canvas.presented is None:
                continue
            widget = canvas.get_tk_widget()
            frame = canvas.presented
            return (widget.winfo_ismapped() and frame.width == widget.winfo_width()
                    and frame.height == widget.winfo_height() and frame.dpi == canvas.figure.dpi)
        return False

    try:
        # Both versions receive the same idle period. The candidate uses the
        # production entry point's background backend warm-up during this time.
        spin(1500)
        form_times = []
        for _ in range(15):
            start = perf_counter()
            app.get_project()
            form_times.append((perf_counter() - start) * 1000)

        draw_times.clear()
        preview_gap = heartbeat(resize, 850)
        preview_redraws, preview_ms = len(draw_times), sum(draw_times)
        root.geometry(geometry)
        spin(300)
        switch_gap = heartbeat(switch, 1050)

        def run_to_flight():
            nonlocal flight_ms
            run_start = perf_counter()
            app.run()
            wait(lambda: ready('flight_combined'))
            flight_ms = (perf_counter() - run_start) * 1000

        flight_ms = None
        run_gap = heartbeat(run_to_flight, 0)
        spin(300)
        motor_start = perf_counter()
        app.plot_tabs.select(app.plot_frames['motor'])
        wait(lambda: ready('motor'))
        motor_ms = (perf_counter() - motor_start) * 1000
        app.plot_tabs.select(app.plot_frames['flight'])
        spin(330)
        resize_gap = heartbeat(resize, 850)
        wait(lambda: ready('flight_combined'))
    finally:
        app.dirty = False
        app._close()

    return {'version': __version__, 'tk_scaling': scaling,
            'form_ms': median(form_times), 'preview_gap_ms': preview_gap,
            'preview_redraws': preview_redraws, 'preview_redraw_ms': preview_ms, 'switch_gap_ms': switch_gap,
            'run_flight_ms': flight_ms, 'run_gap_ms': run_gap, 'motor_ms': motor_ms,
            'chart_resize_gap_ms': resize_gap}


if __name__ == '__main__':
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('scenario', choices=('startup', 'interaction'))
    args = parser.parse_args()
    print(json.dumps(startup() if args.scenario == 'startup' else interaction()), flush=True)
