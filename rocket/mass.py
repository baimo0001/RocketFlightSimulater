"""Mass, nose-referenced CG and transverse inertia of thin cylindrical parts."""
import bisect
from typing import NamedTuple


class MassState(NamedTuple):
    mass_kg: float
    cg_m: float
    inertia_kg_m2: float
    mass_flow_kg_s: float


class MassModel:
    def __init__(self, project, motor, mass_factor=1., cg_shift_m=0.):
        body, engine = project['body'], project['motor']
        self.motor, self.factor, self.shift = motor, mass_factor, cg_shift_m
        self.length=body['length_m']
        radius = body['diameter_m']/2
        parts = [(part['mass_kg'], part['position_m'], part.get('length_m', 0.),
                  part.get('radius_m', radius)) for part in body['parts']]
        parts.append((engine['dry_mass_kg'], engine['position_m'],
                      engine.get('length_m', .1), engine.get('diameter_m', .024)/2))
        self.dry = sum(m for m, x, length, r in parts)
        self.moment = sum(m*x for m, x, length, r in parts)
        self.second = sum(m*(x*x+length*length/12+r*r/2) for m, x, length, r in parts)
        self.fuel_x = engine['propellant_position_m']
        self.fuel_intrinsic = engine.get('length_m', .1)**2/12+engine.get('diameter_m', .024)**2/8
        self.times = tuple(map(float, motor.time))
        self.remaining = tuple(map(float, motor.remaining))

    def at(self, time_s):
        thrust, remaining, _ = self.motor.at(time_s)
        mass = self.dry+remaining
        cg = (self.moment+remaining*self.fuel_x)/mass
        if not 0<=cg+self.shift<=self.length:
            from .project import ProjectError
            raise ProjectError('抽样后的重心超出箭体长度，不能作为有效试验')
        inertia = self.second+remaining*(self.fuel_x*self.fuel_x+self.fuel_intrinsic)-mass*cg*cg
        flow = 0.
        if 0 <= time_s < self.times[-1]:
            if self.motor.mode == 'curve_proportional':
                flow = self.motor.propellant_mass_kg/self.motor.total_impulse_ns*thrust
            else:
                i = min(max(bisect.bisect_right(self.times, time_s)-1, 0), len(self.times)-2)
                flow = max(0., (self.remaining[i]-self.remaining[i+1])/(self.times[i+1]-self.times[i]))
        return MassState(mass*self.factor, cg+self.shift, max(inertia*self.factor, 1e-12), flow*self.factor)
