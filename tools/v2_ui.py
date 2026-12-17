"""Application timing, process invocation to a mapped Tk window, then preview changes."""
import json
import os
from pathlib import Path
import sys
import time

start=float(os.environ.get('UI_START',time.monotonic()))
sys.path.insert(0,str(Path.cwd()))
import tkinter as tk
from rocket.gui import App


def main():
    root=tk.Tk()
    root.attributes('-alpha',0.)
    app=App(root)
    results=dict(gaps=[],preview=[],tk=root.tk.call('info','patchlevel'))
    last=[None]
    def beat():
        now=time.monotonic()
        if last[0] is not None:
            results['gaps'].append(now-last[0])
        last[0]=now
        root.after(10,beat)
    def next_change():
        if len(results['preview'])>=24:
            import numpy as np
            results.update(p95=float(np.percentile(results['preview'],95)),
                           stalls=sum(t>.2 for t in results['gaps']),max_gap=max(results['gaps']))
            Path(sys.argv[1]).write_text(json.dumps(results,indent=2))
            print(results['ready'],results['p95'],results['stalls'],results['max_gap'])
            app.dirty=False
            app._close()
            return
        begin=time.monotonic()
        target=146+len(results['preview'])
        app.variables['body.nose_length_m'].set(str(target))
        def drawn():
            if app.preview_job is None and abs(app.project['body']['nose_length_m']*1000-target)<1.e-6:
                root.update_idletasks()
                results['preview'].append(time.monotonic()-begin)
                root.after(15,next_change)
            elif time.monotonic()-begin>2.0:
                raise AssertionError('preview timed out')
            else:
                root.after(2,drawn)
        root.after(2,drawn)
    def ready():
        root.update_idletasks()
        assert app.schematic.winfo_width()>145
        results['ready']=time.monotonic()-start
        beat()
        root.after(650,next_change)
    root.after(100,ready)
    root.after(36000,root.destroy)
    root.mainloop()


if __name__=='__main__':main()
