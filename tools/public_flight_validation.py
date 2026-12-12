"""Retrospective checks against two public RocketPy flight records, without fitting.

Source commit d703905101a7019ef54cc455af28d2dcff6b5dc2; MIT, license retained.
These are transfer diagnostics: inputs may themselves be reconstructed, and
neither record supplies a surveyed landing coordinate. They are not holdouts
from the 90-case OpenRocket study and do not establish prospective accuracy.
"""
import argparse
import copy
from dataclasses import replace
from datetime import datetime
import hashlib
import json
import math
from pathlib import Path
import numpy as np
from scipy.integrate import quad
from scipy.interpolate import RegularGridInterpolator
from scipy.io import netcdf_file
from rocket.project import default_project, validate_project
from rocket.aerodynamics import ConstantDrag
from rocket.atmosphere import AirState
from rocket.mass import MassModel, MassState
from rocket.models import build_models
from rocket.motor import build_motor
from rocket.kernel import integrate_flight
from rocket.crossflow import BodyLift, BODY_LIFT_K
from tools.rules_dataset import DATA, verify_fingerprint, write_json
from tools.error_warning_fit import score_tree, predicted, confusion

SOURCES=DATA/'public_sources'
PIN='d703905101a7019ef54cc455af28d2dcff6b5dc2'


class Weather:
    def __init__(self,path,date,latitude,longitude):
        hours=(datetime(*date)-datetime(1900,1,1)).total_seconds()/3600
        with netcdf_file(path,mmap=False) as nc:
            def unpack(name):
                v=nc.variables[name]
                return np.array(v.data,float)*getattr(v,'scale_factor',1.)+getattr(v,'add_offset',0.)
            axes=(unpack('time'),unpack('latitude'),unpack('longitude'))
            query=np.array([[hours,latitude,longitude]])
            columns=[]
            for name in ('z','t','u','v'):
                values=unpack(name)
                columns.append([float(RegularGridInterpolator(axes,values[:,i,:,:])(query)[0]) for i in range(values.shape[1])])
            potential=np.array(columns[0])/9.80665
            heights=6371000.*potential/(6371000.-potential)
            table=np.column_stack((heights,unpack('level')*100.,*columns[1:]))
        self.table=table[np.argsort(table[:,0])]

    def interpolate(self,height,column):
        return float(np.interp(height,self.table[:,0],self.table[:,column]))

    def at(self,altitude):
        p=self.interpolate(altitude,1);t=self.interpolate(altitude,2)
        return AirState(p/(287.05287*t),p,t,math.sqrt(1.4*287.05287*t))

    def gravity(self,altitude):return 9.81


class PublishedMass:
    """Preserve the notebook's stated inertia rather than inventing ballast."""
    def __init__(self,project,motor,airframe_mass,cg,inertia):
        self.base=MassModel(project,motor);self.motor=motor;engine=project['motor']
        md=engine['dry_mass_kg'];xm=engine['position_m']
        self.dry=airframe_mass+md;self.moment=airframe_mass*cg+md*xm
        self.second=inertia+airframe_mass*cg**2+md*xm**2
        self.fuel_x=engine['propellant_position_m']
        self.fuel_intrinsic=self.base.fuel_intrinsic

    def at(self,t):
        massflow=self.base.at(t).mass_flow_kg_s
        remaining=self.motor.at(t)[1];mass=self.dry+remaining
        cg=(self.moment+remaining*self.fuel_x)/mass
        inertia=self.second+remaining*(self.fuel_x**2+self.fuel_intrinsic)-mass*cg**2
        return MassState(mass,cg,inertia,massflow)


def tangent_model(project,enabled):
    """Exact tangent-ogive profile in this diagnostic adapter (not a UI shape)."""
    body=project['body'];length=body['nose_length_m'];radius=body['diameter_m']/2
    circle=(length**2+radius**2)/(2*radius)
    def r(x):return math.sqrt(max(0.,circle**2-(length-x)**2))+radius-circle
    cp=length-quad(lambda x:r(x)**2,0,length,epsabs=1e-12)[0]/radius**2
    base=ConstantDrag(project);base.components=((2.,cp),*base.components[1:])
    base.normal_gradient=sum(g for g,x in base.components)
    base.cp_m=sum(g*x for g,x in base.components)/base.normal_gradient
    if not enabled:return base
    model=BodyLift(base,body)
    area=quad(lambda x:2*r(x),0,length,epsabs=1e-12)[0]
    moment=quad(lambda x:2*x*r(x),0,length,epsabs=1e-12)[0]
    total_moment=model.planform_cp_m*model.planform_area_m2-2*radius*length**2/3+moment
    model.planform_area_m2+=area-radius*length
    model.planform_cp_m=total_moment/model.planform_area_m2
    model.lift_scale=BODY_LIFT_K*model.planform_area_m2/model.area
    return model


def thrust(path):
    rows=[]
    for line in path.read_text().splitlines():
        fields=line.split()
        if len(fields)!=2:continue
        try:rows.append(list(map(float,fields)))
        except ValueError:continue
    if rows[0][0]>0:rows.insert(0,[0.,0.])
    return rows


def fixture(name):
    p=default_project();p['attitude']['mode']='B';p['launch']['variable_gravity']=False
    p['solver'].update(max_time_s=600.,rtol=1e-8,atol=1e-10)
    b=p['body'];b['drag_model']='constant';p['recovery'].update(mode='apogee',delay_s=1.,inflation_time_s=0.)
    if name=='bella':
        # RocketPy's positive coordinate points toward the nose; the nose tip is +1.542 m.
        b.update(length_m=2.6776,diameter_m=.156,nose_length_m=.242,fin_count=3,
                 fin_root_m=.280,fin_tip_m=.125,fin_span_m=.200,fin_sweep_m=.155,
                 fin_position_m=2.292,transition_length_m=.05,transition_position_m=2.6276,
                 aft_diameter_m=.135,drag_coefficient=.43)
        airframe,cg,inertia=18.226,1.542,.78267
        engine_dry,engine_cg=.001,2.3776
        count,density,ro,ri,grain_length=3,782.4,.042799,.033147,.1524
        p['launch'].update(altitude_m=407.,rail_length_m=4.2-(.1-(-1.1356)),rail_tilt_deg=1.,rail_azimuth_deg=45.)
        p['recovery'].update(area_m2=math.pi/4,drag_coefficient=1.)
        weather=Weather(SOURCES/'bella_lui_weather_data_ERA5.nc',(2020,2,22,13),47.213476,9.003336)
        record=np.loadtxt(SOURCES/'bella_flight.csv',skiprows=1,delimiter=',',usecols=(2,3))
    else:
        b.update(length_m=3.391,diameter_m=.203,nose_length_m=.610,fin_count=4,
                 fin_root_m=.152,fin_tip_m=.0762,fin_span_m=.165,fin_sweep_m=.165*math.tan(math.radians(13.)),
                 fin_position_m=3.05,transition_length_m=.127,transition_position_m=1.2,
                 aft_diameter_m=.155,drag_coefficient=.44)
        airframe,cg,inertia=18.998,1.3,73.316
        engine_dry,engine_cg=1.848,3.041
        count,density,ro,ri,grain_length=5,1519.708,.033,.015,.12
        p['launch'].update(altitude_m=206.,rail_length_m=3.353-(3.391-1.5),rail_tilt_deg=0.,rail_azimuth_deg=181.)
        p['recovery'].update(area_m2=1.5*math.pi*.6096**2/4,drag_coefficient=1.)
        p['recovery']['main_replace_drogue']=False
        p['recovery']['main'].update(enabled=True,deploy_altitude_m=167.64,delay_s=1.,area_m2=2.2*math.pi*3.048**2/4,drag_coefficient=1.,inflation_time_s=0.)
        weather=Weather(SOURCES/'ndrt_2020_weather_data_ERA5.nc',(2020,2,23,16),41.775447,-86.572467)
        record=np.loadtxt(SOURCES/'ndrt_flight.csv',skiprows=1,delimiter=',',usecols=(3,4));record[:,1]*=.3048
    b['parts']=[dict(name='Published airframe mass (inertia supplied separately)',mass_kg=airframe,position_m=cg,length_m=0.,radius_m=b['diameter_m']/2)]
    p['motor'].update(mode='curve',curve=thrust(SOURCES/(name+'_motor.eng')),
        dry_mass_kg=engine_dry,position_m=engine_cg,propellant_position_m=engine_cg,
        propellant_mass_kg=count*math.pi*(ro**2-ri**2)*grain_length*density,
        length_m=count*grain_length+(count-1)*.003,diameter_m=2*ro,nozzle_position_m=b['length_m'])
    p['wind'].update(mode='table',gust_enabled=False,table=[[float(h-p['launch']['altitude_m']),float(u),float(v)] for h,_,_,u,v in weather.table if h>=p['launch']['altitude_m']])
    ground=p['launch']['altitude_m'];p['wind']['table'].insert(0,[0.,weather.interpolate(ground,3),weather.interpolate(ground,4)])
    p['name']='RocketPy public '+name;validate_project(p)
    return p,weather,record,PublishedMass(p,build_motor(p),airframe,cg,inertia)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=DATA.parent/'reproduced-public-flights.json')
    args=parser.parse_args()
    rules=json.loads((DATA/'rules_v2.json').read_text());rows=[]
    verify_fingerprint(rules)
    recorded=json.loads((DATA/'public_flight_evaluation.json').read_text(encoding='utf-8'))
    if recorded['source_commit']!=PIN or rules['sha256']!=recorded['rules_sha256']:
        raise ValueError('Unexpected public data revision or rules')
    for name,expected in recorded['source_files'].items():
        if hashlib.sha256((SOURCES/name).read_bytes()).hexdigest()!=expected:
            raise ValueError(f'Public flight source changed: {name}')
    for name in ('bella','ndrt'):
        p,weather,record,mass=fixture(name);motor=build_motor(p)
        measured=float(record[:,1].max())
        for enabled in (False,True):
            model_name='crossflow' if enabled else 'legacy';project=copy.deepcopy(p)
            project['body']['crossflow_enabled']=enabled
            base=build_models(project);models=replace(base,atmosphere=weather,mass=mass,aerodynamics=tangent_model(project,enabled))
            flight=integrate_flight(project,motor,models=models,retain_samples=False)
            summary=flight['summary'];e,n=base.wind.velocity(0.,(0.,0.,10.))[:2]
            features={**summary,'wind_m_s':math.hypot(e,n),'rail_length_m':project['launch']['rail_length_m']}
            tree=rules['models'][model_name]['outputs']['apogee_label'];score=float(score_tree(tree,[features])[0])
            error=(summary['apogee_m']-measured)/measured
            rows.append(dict(case=name,model=model_name,status=flight['status'],measured_apogee_m=measured,
                apogee_m=summary['apogee_m'],signed_relative_error=error,measured_label=abs(error)>.05,
                frozen_apogee_notice=bool(predicted([score],tree['thresholds']['notice'])[0]),
                score=score,features=features,project=project,
                source_apogee_samples=len(record),published_inertia_kg_m2=.78267 if name=='bella' else 73.316))
            print(name,model_name,flight['status'],'apogee',summary['apogee_m'],'measured',measured,'relative',error,flush=True)
    report=dict(kind='retrospective public flight transfer diagnostic; no fitting',source_commit=PIN,
        rules_sha256=rules['sha256'],source_files={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(SOURCES.iterdir()) if p.is_file()},
        limitations=['Two flights cannot establish 95% recall or 10% FPR.',
          'No surveyed landing position: landing-warning performance cannot be scored.',
          'Published input estimates may be post-flight reconstructions; not an independent pre-flight validation.',
          'Tangent ogive and stated transverse inertia supplied via explicit diagnostic adapters; no aerodynamic coefficient fitted.',
          'ERA5 pressure/temperature/wind bilinear in latitude/longitude, linear in time and height; not an on-site measured wind profile.',
          'Deterministic recovery event triggers with published lags; notebook sensor noise and 105 Hz event sampling are not replayed.',
          'Use full archived thrust curve (Bella 2.50 s, NDRT 3.45 s), not notebook burn-time truncations (2.43 s, 3.433 s).',
          'NDRT notebook inertia 73.316 kg m² is retained despite exceeding a plausible thin-body mass distribution; requires source clarification.',
          'Rocket flight database v1.2 excluded as overall-accuracy evidence: it only admits OpenRocket Plus errors within 10%.'],rows=rows)
    report['metrics']={model:confusion([r['measured_label'] for r in rows if r['model']==model],[r['frozen_apogee_notice'] for r in rows if r['model']==model]) for model in ('legacy','crossflow')}
    write_json(args.output,report)


if __name__=='__main__':main()
