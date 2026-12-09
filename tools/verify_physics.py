"""Verification without OpenRocket: closed forms, invariants and a separate RK4.

The planar reference uses signed pitch angles and its own force equations; it
does not import the production RHS, mass model, atmosphere or wind algorithms.
Constant providers isolate the DUT kernel from empirical coefficient choices.
"""
import argparse
import json
import math
from pathlib import Path
import numpy as np
from rocket.aerodynamics import AeroCoefficients, DragEstimate
from rocket.atmosphere import AirState
from rocket.kernel import integrate_flight
from rocket.mass import MassState
from rocket.models import FlightModels
from rocket.project import default_project
from rocket.recovery import RecoverySystem

G=9.80665


class ConstantAir:
    def __init__(self,rho=1.,g=G):self.rho,self.g=rho,g
    def at(self,z):return AirState(self.rho,101325.,288.15,340.)
    def gravity(self,z):return self.g


class UniformWind:
    def __init__(self,east=0.,north=0.):self.value=(east,north,0.)
    def velocity(self,t,position):return self.value


class FixedMass:
    def __init__(self,mass=1.,cg=.45,inertia=.03):self.value=MassState(mass,cg,inertia,0.)
    def at(self,t):return self.value


class Coefficients:
    mode='verification_constants'
    def __init__(self,ca=.4,cna=8.,cp=.65):self.ca,self.cna,self.cp=ca,cna,cp
    def coeffs(self,mach,reynolds,alpha,powered=False):
        return AeroCoefficients(self.ca,self.cna,self.cp,DragEstimate(self.ca,0.,0.,0.,0.,reynolds))
    def normal_components(self,mach,reynolds,alpha):return ((self.cna,self.cp),)


class TestMotor:
    def __init__(self,thrust=0.):
        self.force=thrust;self.duration=self.burnout_time=10. if thrust else 0.
        self.time=np.array([0.,10. if thrust else 1e-9])
    def at(self,t):return self.force,0.,None


def setup(rho=1.,g=G,wind=0.,ca=.4,cna=8.,thrust=0.):
    p=default_project();p['body']['diameter_m']=.1;p['attitude']['mode']='B'
    p['solver'].update(method='DOP853',rtol=1e-11,atol=1e-12,max_step_s=.002,output_step_s=.01,max_time_s=2.)
    p['recovery']['mode']='none'
    providers=FlightModels(ConstantAir(rho,g),UniformWind(wind),Coefficients(ca,cna),RecoverySystem(p['recovery']),FixedMass())
    return p,TestMotor(thrust),providers


def vacuum_invariants():
    p,m,models=setup(rho=0.,g=0.,ca=0.,cna=0.)
    a=np.array([.2,.3,math.sqrt(.87)]);omega=np.cross(a,np.array([.7,-.2,.1]));rate=np.linalg.norm(omega)
    initial=[0.,0.,100.,4.,6.,8.,*a,*omega]
    f=integrate_flight(p,m,models=models,initial_state=initial)
    samples=f['samples'];times=np.array([s['time_s'] for s in samples])
    positions=np.array([[s['east_m'],s['north_m'],s['altitude_m']] for s in samples])
    velocities=np.array([[s['velocity_east_m_s'],s['velocity_north_m_s'],s['velocity_m_s']] for s in samples])
    axes=np.array([[s['axis_east'],s['axis_north'],s['axis_up']] for s in samples])
    rates=np.array([[s['omega_east_rad_s'],s['omega_north_rad_s'],s['omega_up_rad_s']] for s in samples])
    exact=np.outer(np.cos(rate*times),a)+np.outer(np.sin(rate*times),np.cross(omega/rate,a))
    energy=.5*np.sum(velocities**2,axis=1)+.5*.03*np.sum(rates**2,axis=1)
    result=dict(max_position_error_m=float(np.max(abs(positions-(np.array([0.,0.,100.])+times[:,None]*[4.,6.,8.])))),
        max_momentum_error_kg_m_s=float(np.max(abs(velocities-[4.,6.,8.]))),
        max_angular_momentum_error_kg_m2_s=float(np.max(abs(.03*(rates-omega)))),
        max_energy_drift_j=float(np.max(abs(energy-energy[0]))),
        max_rodrigues_axis_error=float(np.max(abs(axes-exact))))
    assert max(result.values())<1e-8,result
    return result


def constant_torque():
    p,m,models=setup(rho=0.,g=0.,ca=0.,cna=0.,thrust=5.)
    p['solver']['max_time_s']=1.;p['attitude']['thrust_offset_east_m']=.003
    theta0,rate0=.01,.02
    initial=[0.,0.,100.,0.,0.,0.,math.sin(theta0),0.,math.cos(theta0),0.,rate0,0.]
    f=integrate_flight(p,m,models=models,initial_state=initial)
    error=0.
    for s in f['samples']:
        t=s['time_s'];expected=theta0+rate0*t-.5*(.003*5/.03)*t*t
        angle=math.atan2(s['axis_east'],s['axis_up']);error=max(error,abs(angle-expected))
    assert error<1e-8,error
    return dict(angular_acceleration_rad_s2=-.003*5/.03,max_pitch_angle_error_rad=error)


def parachute_transient():
    p,m,_=setup(rho=1.2,ca=0.,cna=0.,wind=4.)
    p['solver']['max_time_s']=8.;p['motor']['ejection_delay_s']=0.
    p['recovery'].update(mode='motor_delay',delay_s=0.,inflation_time_s=0.,area_m2=.3,drag_coefficient=1.2)
    models=FlightModels(ConstantAir(1.2),UniformWind(4.),Coefficients(0.,0.),RecoverySystem(p['recovery']),FixedMass())
    f=integrate_flight(p,m,models=models,initial_state=[0.,0.,500.,4.,0.,0.])
    terminal=math.sqrt(2*G/(1.2*.3*1.2));height_error=velocity_error=drift_error=0.
    for s in f['samples']:
        t=s['time_s'];expected_h=500-terminal*terminal/G*math.log(math.cosh(G*t/terminal))
        height_error=max(height_error,abs(s['altitude_m']-expected_h))
        velocity_error=max(velocity_error,abs(s['velocity_m_s']+terminal*math.tanh(G*t/terminal)))
        drift_error=max(drift_error,abs(s['east_m']-4*t))
    result=dict(terminal_speed_m_s=terminal,max_height_error_m=height_error,
        max_velocity_error_m_s=velocity_error,max_wind_drift_error_m=drift_error)
    assert max(height_error,velocity_error,drift_error)<1e-7,result
    return result


def planar_rhs(y,time=0.,varying=False,ca=.4):
    # Independent 2D formulation: theta measured eastward from vertical.
    x,z,vx,vz,theta,rate=map(float,y)
    wind=3.+.01*(z-100.)+.3*math.sin(2*time) if varying else 3.
    relative_x,relative_z=vx-wind,vz;speed=math.hypot(relative_x,relative_z)
    path=math.atan2(relative_x,relative_z)
    delta=math.atan2(math.sin(theta-path),math.cos(theta-path))
    q=.5*speed*speed;area=math.pi*.1*.1/4;arm=.65-.45
    axial=q*area*ca;normal=q*area*8.*delta
    fx=-axial*math.sin(theta)+normal*math.cos(theta)
    fz=-axial*math.cos(theta)-normal*math.sin(theta)
    damping=q*area/speed*8.*arm*arm
    torque=-q*area*8.*arm*delta-damping*rate
    return (vx,vz,fx,fz-G,rate,torque/.03)


def fixed_rk4(initial,step,duration=2.,varying=False):
    # No SciPy solver, production dynamics or force helper is used here.
    y=list(initial);rows=[list(y)];count=int(round(duration/step))
    for index in range(count):
        time=index*step
        a=planar_rhs(y,time,varying);b=planar_rhs([v+.5*step*k for v,k in zip(y,a)],time+.5*step,varying)
        c=planar_rhs([v+.5*step*k for v,k in zip(y,b)],time+.5*step,varying);d=planar_rhs([v+step*k for v,k in zip(y,c)],time+step,varying)
        y=[v+step*(ka+2*kb+2*kc+kd)/6 for v,ka,kb,kc,kd in zip(y,a,b,c,d)]
        rows.append(y)
    return rows


def independent_planar(varying=False):
    p,m,models=setup(wind=3.)
    if varying:
        class PrescribedWind:
            def velocity(self,time,position):return (3.+.01*(position[2]-100.)+.3*math.sin(2*time),0.,0.)
        models=FlightModels(models.atmosphere,PrescribedWind(),models.aerodynamics,models.recovery,models.mass)
    initial=[0.,100.,1.,80.,.04,.03]
    x,z,vx,vz,theta,rate=initial
    f=integrate_flight(p,m,models=models,initial_state=[x,0.,z,vx,0.,vz,math.sin(theta),0.,math.cos(theta),0.,rate,0.])
    samples=f['samples'];times=np.array([s['time_s'] for s in samples])
    target=np.array([[s['east_m'],s['altitude_m'],s['velocity_east_m_s'],s['velocity_m_s'],
                      math.atan2(s['axis_east'],s['axis_up']),s['omega_north_rad_s']] for s in samples])
    scales=np.maximum(np.max(abs(target),axis=0),[1.,1.,1.,1.,.01,.01])
    results=[]
    for step in (.01,.005,.0025,.00125):
        reference=np.array(fixed_rk4(initial,step,varying=varying));grid=np.arange(len(reference))*step
        predicted=np.array([np.interp(times,grid,reference[:,i]) for i in range(6)]).T
        errors=np.max(abs(predicted-target),axis=0)
        results.append(dict(step_s=step,max_normalized_error=float(np.max(errors/scales)),
                            absolute_errors=errors.tolist()))
    for a,b in zip(results[:-1],results[1:]):b['observed_order']=math.log2(a['max_normalized_error']/b['max_normalized_error'])
    # Output grid is shared by all fixed steps. Tiny non-grid event samples are
    # excluded from the order fit by interpolating only regular output points.
    regular=np.isclose(times/.01,np.round(times/.01),atol=1e-9)
    for row in results:
        step=row['step_s'];reference=np.array(fixed_rk4(initial,step,varying=varying));indices=np.rint(times[regular]/step).astype(int)
        row['regular_grid_error']=float(np.max(abs(reference[indices]-target[regular])/scales))
    for a,b in zip(results[:-1],results[1:]):b['regular_grid_observed_order']=math.log2(a['regular_grid_error']/b['regular_grid_error'])
    energy=np.array([.5*((s['velocity_east_m_s']-3.)**2+s['velocity_m_s']**2)+G*s['altitude_m']
                    +.5*.03*s['omega_north_rad_s']**2 for s in samples])
    max_increase=float(np.max(np.diff(energy)))
    assert results[-1]['regular_grid_error']<1e-5,results
    assert all(row['regular_grid_observed_order']>3.5 for row in results[1:]),results
    if not varying:assert max_increase<1e-6,max_increase
    return dict(reference='Independent signed-angle planar equations and fixed-step RK4',
        channels=['east_m','altitude_m','velocity_east_m_s','velocity_up_m_s','pitch_rad','pitch_rate_rad_s'],
        scale_floors=[1.,1.,1.,1.,.01,.01],convergence=results,
        max_air_relative_mechanical_energy_increase_j=max_increase if not varying else None,
        wind='3 + .01*(z-100) + .3*sin(2*t) m/s east' if varying else '3 m/s east',
        dissipation_checked=not varying)


def verify_all():
    return dict(vacuum_invariants=vacuum_invariants(),constant_torque=constant_torque(),
        parachute_transient=parachute_transient(),independent_planar_rk4=independent_planar(),
        independent_time_height_wind_rk4=independent_planar(varying=True),
        scope='Equation implementation and numerical verification; empirical aerodynamics and real flight accuracy require separate measured data.')


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();result=verify_all();args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n');print(json.dumps(result,indent=2))


if __name__=='__main__':main()
