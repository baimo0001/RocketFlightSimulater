"""Measure parameter edit + Run to the first presented flight plot, not the schematic."""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0,str(Path.cwd()))
import tkinter as tk
from rocket.gui import App
from rocket.project import load_project


def main():
    import numpy as np
    root=tk.Tk()
    root.attributes('-alpha',0.)
    p=load_project(Path(sys.argv[1]))
    p['attitude']['mode']='B'
    p['wind']['speed_m_s']=3.
    app=App(root,p)
    samples=[]
    jumps=[]
    last=time.monotonic()
    started=None
    old=app._queue_motor_preload

    def beat():
        nonlocal last
        now=time.monotonic()
        jumps.append(now-last)
        last=now
        root.after(10,beat)

    def run():
        nonlocal started
        started=time.monotonic()
        app.variables['body.drag_coefficient'].set(str(.49+.001*len(samples)))
        app.run()

    def presented(canvas):
        nonlocal started
        old(canvas)
        if started is None:return
        samples.append(time.monotonic()-started)
        started=None
        if len(samples)<21:
            root.after(200,run)
            return
        data=dict(first_s=samples[0],values_s=samples[1:],p95_s=float(np.percentile(samples[1:],95)),
                  stalls=sum(t>.2 for t in jumps),max_gap_s=max(jumps))
        Path(sys.argv[2]).write_text(json.dumps(data,indent=2))
        print(data['p95_s'],data['stalls'],data['max_gap_s'],flush=True)
        app.dirty=False
        root.after(30,app._close)
    app._queue_motor_preload=presented
    root.after(50,beat)
    root.after(500,run)
    root.after(75000,root.destroy)
    root.mainloop()


if __name__=='__main__':main()
