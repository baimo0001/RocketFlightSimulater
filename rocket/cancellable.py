"""Keep exceptions from cancellation outside ODEPACK's Fortran callback."""
from . import kernel
from .project import ProjectError


def integrate_flight(project, motor, environment=None, cancel=None, **options):
    # The frozen kernel also checks the cancel token in its RHS. Several
    # scipy/f2py builds abort the entire process if this raises inside LSODA.
    if cancel is None or project['solver']['method'] != 'LSODA':
        return kernel.integrate_flight(project,motor,environment,cancel=cancel,**options)
    if cancel.is_set():
        raise ProjectError('计算已取消')
    result = kernel.integrate_flight(project,motor,environment,cancel=None,**options)
    if cancel.is_set():
        raise ProjectError('计算已取消')
    return result
