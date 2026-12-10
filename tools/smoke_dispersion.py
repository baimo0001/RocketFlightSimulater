"""Exercise the real dispersion window and spawn workers in a frozen app."""
import json
from pathlib import Path
from time import monotonic


def start_gui_smoke(app, directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    deadline = monotonic() + 100
    panel = app.open_dispersion()
    from rocket.dispersion import validate_config
    panel._set_config(validate_config(dict(trials=6, seed=321, workers=2, latitude_deg=30., longitude_deg=120.)))
    errors = []
    kinds = ('dispersion_scatter', 'dispersion_deployment', 'dispersion_sensitivity')
    frames = []
    export = None

    def failed(message):
        errors.append(str(message))
        (directory / 'error.txt').write_text(str(message), encoding='utf-8')
        app.dirty = False
        app._close()

    app.root.report_callback_exception = lambda kind, value, tb: failed(value)
    panel.run()

    def poll():
        nonlocal export
        if errors or app.closed:
            return
        if monotonic() > deadline:
            failed('Dispersion GUI did not finish its complete run/plots/export')
            return
        if panel.result is None:
            if panel.cancel_event is None:
                failed(panel.status.get())
                return
        elif len(frames) < len(kinds):
            kind = kinds[len(frames)]
            panel.result_tabs.select(panel.plot_frames[kind])
            canvas = panel.plots.get(kind)
            if canvas is not None and canvas.presented is not None:
                widget = canvas.get_tk_widget()
                frame = canvas.presented
                if (widget.winfo_ismapped() and frame.width == widget.winfo_width()
                        and frame.height == widget.winfo_height()):
                    frames.append(kind)
        elif export is None:
            from rocket.dispersion_report import export_dispersion
            panel.result_tabs.select(panel.plot_frames['dispersion_scatter'])
            export = app.render_executor.submit(export_dispersion, panel.result, directory / 'report')
        elif export.done():
            try:
                export.result()
                result = panel.result
                assert result['completed'] == 6 and sum(r['status']=='landed' for r in result['trials']) == 6
                assert result['summary']['validity']['assessed']==6
                assert '离轨攻角' in panel.summary_text.get('1.0','end')
                snapshot = dict(ok=True, version=result['version'], plots=frames,
                                completed=result['completed'], seed=result['config']['seed'], workers=result['workers'])
                (directory / 'smoke.json').write_text(json.dumps(snapshot, indent=2), encoding='utf-8')
                if app.root.tk.call('tk', 'windowingsystem') == 'win32':
                    from PIL import ImageGrab
                    window = panel.window
                    x, y = window.winfo_rootx(), window.winfo_rooty()
                    ImageGrab.grab(bbox=(x, y, x+window.winfo_width(), y+window.winfo_height())).save(directory/'window.png')
                app.dirty = False
                app._close()
                return
            except Exception as error:
                failed(error)
                return
        app.root.after(25, poll)

    app.root.after(25, poll)
