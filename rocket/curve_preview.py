"""Short-lived chart. It never becomes an exportable result."""
from copy import deepcopy
from time import monotonic
import numpy as np

from .kernel import integrate_flight
from .motor import build_motor


def quick_curve(project, cancel):
    if project['attitude']['physics']=='legacy16':
        return None
    deadline = monotonic()+.20

    class Stop:
        def is_set(self):
            return cancel.is_set() or monotonic()>deadline

    p = deepcopy(project)
    p['solver'].update(method='LSODA',max_step_s=1.,output_step_s=.5,rtol=1.e-3,atol=1.e-4)
    p['attitude']['max_step_s'] = .07
    stop = Stop()
    # A callback exception inside the Fortran LSODA wrapper can terminate
    # its process. Check cancellation outside that solver only. Long cases
    # use RK45 with an interruptible budget, leaving the primary run intact.
    motor = build_motor(p,stop)
    if stop.is_set():
        return None
    from .accelerator import Point
    fast = (Point is not None and p['wind']['mode']=='constant' and not p['wind']['gust_enabled']
            and p['body']['drag_model']=='constant' and p['solver']['max_time_s']<=300.)
    if not fast:
        p['solver']['method']='RK45'
    end = p['solver']['max_time_s']
    grid = np.arange(0.,end,max(.5,end/2000))
    f = integrate_flight(p,motor,{'skip_risk':True},cancel=None if fast else stop,
                         retain_samples=False,observation_times=grid)
    if f['status']!='landed' or stop.is_set():
        return None
    finish = f['summary']['flight_time_s']
    values = {float(t):h for t,h in zip(grid,f['observed_heights_m']) if t<finish}
    values.update({e['time_s']:e['altitude_m'] for e in f['events'] if e['time_s']<finish})
    values[finish] = 0.
    return sorted(values.items())


def paint(canvas, points, width, height):
    """The provisional view is only altitude vs time. Never show old numbers."""
    left, right, top, bottom = 68, max(160,width-34), 58, max(95,height-40)
    peak = max(1.,max(h for _,h in points))
    duration = max(.001,points[-1][0])
    canvas.delete('all')
    canvas.create_text(18,20,anchor='w',text='粗步长预览  ·  高度（米）',fill='#854712')
    if width>410:
        canvas.create_text(right,20,anchor='e',text='正在计算完整曲线',fill='#526879')
    for i in range(5):
        y = bottom-(bottom-top)*i/4
        canvas.create_line(left,y,right,y,fill='#dee8ed')
        canvas.create_text(left-9,y,text=f'{peak*i/4:.3g}',anchor='e',fill='#425870')
    for i in range(5 if width>310 else 3):
        frac=i/(4 if width>310 else 2)
        x=left+frac*(right-left)
        canvas.create_text(x,bottom+16,text=f'{duration*frac:.2f} s',fill='#425870')
    xy=[(left+t/duration*(right-left),bottom-h/peak*(bottom-top)) for t,h in points]
    canvas.create_line(*xy,fill='#2479b5',width=2.2)
