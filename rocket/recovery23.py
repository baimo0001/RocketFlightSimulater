"""Segment solver for the last, fully deployed, unpowered 23.09 descent.

As in OpenRocket's AbstractEulerStepper, acceleration is constant within a
step. This comparison profile uses its own step control. Standard and legacy
simulations always use their original solver and step limits.
"""
import math
from types import SimpleNamespace

import numpy as np


def descent(rhs, start, end, state, names, check_cancel):
    times = [start]
    states = [state.copy()]
    acc = []
    last = None
    t = start
    dt = .001
    hit = False
    while t < end:
        check_cancel()
        y = states[-1]
        a = np.asarray(rhs(t,y)[3:6])
        if last is not None:
            change = math.dist(a,last)
            dt = min(.5,max(.001,dt/change)) if change else .5
        last = a
        dt = min(dt,end-t)
        if y[2]+dt*(y[5]+.5*dt*a[2]) <= 0:
            # Stable first positive root for a descending point.
            root = math.sqrt(max(0.,y[5]**2-2*a[2]*y[2]))
            dt = 2*y[2]/(root-y[5])
            hit = True
        value = y.copy()
        value[:3] += dt*(y[3:6]+.5*dt*a)
        value[3:6] += dt*a
        if hit:
            value[2] = 0.
        if not (np.isfinite(value).all() and t+dt>t):
            raise ArithmeticError('兼容模式伞降状态无效')
        t += dt
        acc.append(a)
        states.append(value)
        times.append(t)
        if hit:
            break
    ts = np.array(times)
    ys = np.array(states)
    accelerations = np.array(acc)

    def dense(query):
        u = np.atleast_1d(query)
        j = np.clip(np.searchsorted(ts,u,side='right')-1,0,len(accelerations)-1)
        h = (u-ts[j])[:,None]
        values = ys[j]
        values[:,:3] += h*(values[:,3:6]+.5*h*accelerations[j])
        values[:,3:6] += h*accelerations[j]
        return values[0] if np.ndim(query)==0 else values.T

    events = [[t] if name=='landing' and hit else [] for name in names]
    return SimpleNamespace(t=ts,y=ys.T,sol=dense,success=True,t_events=events,nfev=len(acc))
