"""Measure a real Monte Carlo GUI run and its main-thread heartbeat."""
import argparse
import json
from pathlib import Path
from statistics import median
import sys
from time import perf_counter, thread_time


def benchmark(trials, workers, output):
    import tkinter as tk
    if sys.platform == 'win32':
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    from rocket.gui import App
    from rocket.dispersion import validate_config

    root = tk.Tk()
    app = App(root)
    app.backend_job = root.after(150, app.warm_plot_backend)
    root.geometry('1220x790+20+20')
    # Map the owner first: mapping it after the Toplevel can obscure the
    # measured window on Windows even though its Tk callbacks still run.
    root.update()
    panel = app.open_dispersion()
    panel.window.geometry('1200x800+40+40')
    panel.lift()
    panel._set_config(validate_config(dict(trials=trials, workers=workers, seed=20261207,
        latitude_deg=30., longitude_deg=120.,
        risk_zones=[dict(name='示例区域', east_m=0., north_m=-160., radius_m=40.)])))
    gaps, errors = [], []
    started = last = last_cpu = None
    intervals = []
    result = export = None
    deadline = perf_counter() + 600
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)

    def fail(kind, value, traceback):
        errors.append(str(value))
        app.dirty = False
        app._close()
    root.report_callback_exception = fail

    def begin():
        nonlocal started, last, last_cpu
        started = last = perf_counter()
        last_cpu = thread_time()
        panel.run()
    root.after(1500, begin)

    def poll():
        nonlocal last, last_cpu, result, export
        now = perf_counter()
        if started is not None and result is None:
            gaps.append((now-last)*1000)
            cpu = thread_time()
            intervals.append(dict(at_s=now-started, wall_ms=(now-last)*1000,
                                  main_cpu_ms=(cpu-last_cpu)*1000))
            last_cpu = cpu
            last = now
        if now > deadline:
            raise TimeoutError('Monte Carlo benchmark timed out')
        if panel.result is not None:
            result = panel.result
            panel.result_tabs.select(panel.plot_frames['dispersion_scatter'])
            plot = panel.plots.get('dispersion_scatter')
            if plot is not None and plot.presented is not None and export is None:
                from rocket.dispersion_report import export_dispersion
                export = app.render_executor.submit(export_dispersion, result, output/'report')
            if export is not None and export.done():
                export.result()
                summary = dict(version=result['version'], requested=trials, completed=result['completed'],
                    valid=result['summary']['counts']['valid_landings'], workers=result['workers'],
                    compute_elapsed_s=result['elapsed_s'],
                    gui_wall_through_export_s=now-started,
                    heartbeat_target_ms=10, heartbeat_max_ms=max(gaps), heartbeat_median_ms=median(gaps),
                    longest_intervals=sorted(intervals, key=lambda entry: entry['wall_ms'], reverse=True)[:8],
                    seed=result['config']['seed'], window='1200x800',
                    tk_scaling=float(root.tk.call('tk','scaling')), ellipse=result['summary']['ellipse'])
                (output/'benchmark.json').write_text(json.dumps(summary, indent=2)+'\n', encoding='utf-8')
                if sys.platform == 'win32':
                    from PIL import ImageGrab
                    win = panel.window
                    x,y = win.winfo_rootx(), win.winfo_rooty()
                    ImageGrab.grab(bbox=(x,y,x+win.winfo_width(),y+win.winfo_height())).save(output/'window.png')
                print(json.dumps(summary), flush=True)
                app.dirty = False
                app._close()
                return
        elif started is not None and panel.cancel_event is None:
            raise RuntimeError(panel.status.get())
        root.after(10, poll)

    root.after(10, poll)
    root.mainloop()
    app.render_executor.shutdown(wait=True)
    app.preview_executor.shutdown(wait=True)
    if errors or result is None:
        raise RuntimeError(errors or 'No Monte Carlo result')


if __name__ == '__main__':
    from multiprocessing import freeze_support
    freeze_support()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--trials', type=int, default=1000)
    parser.add_argument('--workers', type=int, default=4)
    parser.add_argument('--output', type=Path, default=Path('validation/dispersion-benchmark'))
    args = parser.parse_args()
    benchmark(args.trials, args.workers, args.output)
