"""Batch the evaluations of SciPy RK dense polynomials without resampling a grid."""
import numpy as np


class BatchDense:
    def __init__(self,solution):
        self.source=solution
        parts=solution.interpolants
        self.edges=solution.ts
        self.h=np.array([p.h for p in parts])
        self.y=np.stack([p.y_old for p in parts])
        self.q=np.stack([p.Q for p in parts])

    def __call__(self,queries):
        if np.ndim(queries)==0:
            return self.source(queries)
        indices=np.clip(np.searchsorted(self.edges,queries,side='left')-1,0,len(self.h)-1)
        h=self.h[indices]
        u=(queries-self.edges[indices])/h
        powers=np.cumprod(np.broadcast_to(u[:,None],(len(u),self.q.shape[-1])),axis=1)
        slope=np.einsum('ijk,ik->ij',self.q[indices],powers)
        return (self.y[indices]+slope*h[:,None]).T


def batch_dense(solution):
    parts=getattr(solution,'interpolants',None)
    if (parts and len(parts)>3 and type(parts[0]).__name__=='RkDenseOutput'
            and all(hasattr(parts[0],k) for k in ('Q','h','y_old'))):
        return BatchDense(solution)
    return solution


def sample_states(times,segments,rail):
    """Use the ending segment at an event and the stored initial axis before lift."""
    if not segments:
        for t in times:yield t,np.array([0.]*6+list(rail)+[0.]*3),True
        return
    first=0
    for start,end,dense,on_rail in segments:
        stop=np.searchsorted(times,end+1.e-9,side='right')
        active=max(first,np.searchsorted(times,start-1.e-9,side='left'))
        for t in times[first:active]:yield t,np.array([0.]*6+list(rail)+[0.]*3),on_rail
        if active<stop:
            values=dense(times[active:stop])
            for t,y in zip(times[active:stop],values.T):
                yield t,y,on_rail
        first=stop
    for t in times[first:]:yield t,np.array([0.]*6+list(rail)+[0.]*3),True
