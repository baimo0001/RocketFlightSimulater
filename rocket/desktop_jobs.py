"""Isolate the two interactive curve computations from Tk's event loop."""
from concurrent.futures import ProcessPoolExecutor
import multiprocessing


def _initialize(epoch):
    global _epoch
    _epoch = epoch
    # Set limits only in spawned chart workers, before importing BLAS.
    import os
    for name in ('OPENBLAS_NUM_THREADS','OMP_NUM_THREADS','VECLIB_MAXIMUM_THREADS','MKL_NUM_THREADS'):
        os.environ[name] = '1'
    from . import curve_preview, pipeline, model_sensitivity  # load once in each process
    from . import accelerator  # import the optional extension before the first chart
    import gc
    gc.collect()


def _warm():
    return True


class _Stop:
    def __init__(self, epoch):
        self.epoch = epoch

    def is_set(self):
        return self.epoch != _epoch.value


def _primary(p, epoch):
    from .pipeline import run_project
    # LSODA cannot reliably propagate a Python exception from a Fortran
    # callback. A superseded run will be discarded by its parent.
    return run_project(p, None if p['solver']['method']=='LSODA' else _Stop(epoch), compare_models=False)


def _preview(p, epoch):
    from .curve_preview import quick_curve
    return quick_curve(p, _Stop(epoch))


def _compare(p, nominal, epoch):
    from .model_sensitivity import evaluate
    from .motor import build_motor
    stop = _Stop(epoch)
    return evaluate(p,build_motor(p,stop),{},nominal,None if p['solver']['method']=='LSODA' else stop)


class FlightWorkers:
    """A fresh generation invalidates old jobs, even if the next run starts immediately."""
    def __init__(self):
        ctx = multiprocessing.get_context('spawn')
        self.epoch = ctx.Value('L',0)
        self.pool = ProcessPoolExecutor(max_workers=2,mp_context=ctx,initializer=_initialize,
                                        initargs=(self.epoch,))
        for _ in range(2):
            self.pool.submit(_warm)

    def cancel(self):
        self.epoch.value += 1

    def curves(self, project):
        self.cancel()
        epoch = self.epoch.value
        return self.pool.submit(_preview,project,epoch), self.pool.submit(_primary,project,epoch)

    def comparison(self, project, flight):
        nominal = {k:flight[k] for k in ('status','summary','east_m','north_m')}
        return self.pool.submit(_compare,project,nominal,self.epoch.value)

    def close(self):
        self.cancel()
        self.pool.shutdown(wait=False,cancel_futures=True)

class ResultSignal:
    """Wake Tk from a completed future without calling Tcl on a worker thread.

    The timer remains the fallback on platforms without Tk file handlers.
    """
    def __init__(self, tk, callback):
        import socket
        from tkinter import READABLE
        self.reader,self.writer = socket.socketpair()
        self.reader.setblocking(False)
        self.writer.setblocking(False)
        self.tk = tk

        def ready(*_):
            try:
                self.reader.recv(4096)
            except BlockingIOError:
                return
            callback()
        tk.createfilehandler(self.reader,READABLE,ready)

    def watch(self,*futures):
        writer=self.writer
        def wake(_):
            try:
                writer.send(b'.')
            except OSError:
                pass  # Window closed, or the reader already has a notification.
        for future in futures:
            future.add_done_callback(wake)

    def close(self):
        self.tk.deletefilehandler(self.reader)
        self.reader.close()
        self.writer.close()
