"""Archived university flight, ascent only. No measured weather or endpoint."""
from dataclasses import replace
import json
import re

import numpy as np

from rocket.aerodynamics import ConstantDrag,stability_components
from rocket.kernel import integrate_flight
from rocket.models import build_models
from rocket.motor import build_motor
from rocket.project import default_project,validate_project
from tools.public_flight_validation import PublishedMass,thrust
from tools.rules_dataset import verify_fingerprint


def replay(local,raw,card,weather_path):
    root='../../data/rockets/valkyrie/'
    config=json.loads(local(root+'VLK.json').read_text())['VLK']
    site=json.loads(local(root+'Dima.json').read_text())['Environment']
    trace=np.genfromtxt(local(root+'flightInfo_merged.csv'),delimiter=',',names=True)
    def group(name):
        return {k:v.get('value') if isinstance(v,dict) else v for k,v in config[name].items()}
    frame,engine,nose,fin,tail,buttons=map(group,('rocket','motor','nose','fins','tail','rail_buttons'))
    dump=''.join(''.join(out.get('text',[])) for cell in json.loads(raw)['cells'] for out in cell.get('outputs',[]))
    def cached(key):
        return float(re.search(re.escape(key)+r': ([0-9.]+)',dump).group(1))

    source=local('../../data/motors/cesaroni/Cesaroni_1997K650-21A.eng')
    p=default_project()
    tip=nose['nose_position']
    cg=tip-frame['rocket_center_of_mass_without_motor']
    length=tip-tail['position']+tail['length']
    b=p['body']
    b.update(length_m=length,diameter_m=2*frame['rocket_radius'],nose_shape='ellipsoid',
             nose_length_m=nose['nose_length'],fin_count=fin['fin_n'],fin_position_m=tip-fin['fin_position'],
             fin_root_m=fin['fin_root_chord'],fin_tip_m=fin['fin_tip_chord'],fin_span_m=fin['fin_span'],
             fin_sweep_m=fin['fin_sweep_length'],drag_model='constant',drag_coefficient=engine['power_off_drag'],
             parts=[dict(name='Published airframe',mass_kg=frame['rocket_mass'],position_m=cg,length_m=0.,radius_m=frame['rocket_radius'])])
    mount=tip-frame['motor_position']
    p['motor'].update(mode='curve',curve=thrust(source),dry_mass_kg=engine['motor_dry_mass'],
                      position_m=mount-engine['motor_dry_mass_position'],
                      propellant_mass_kg=cached('Total Propellant Mass'),
                      propellant_position_m=mount-engine['grains_center_of_mass_position'],
                      length_m=.488,diameter_m=.054,nozzle_position_m=mount-engine['nozzle_position'])
    p['launch'].update(rail_length_m=5.-buttons['upper_button_position'],rail_tilt_deg=3.,rail_azimuth_deg=30.)
    p['recovery'].update(mode='none')
    p['attitude']['mode']='B'
    p['solver'].update(max_time_s=120.,max_step_s=.04)
    motor=build_motor(p)
    mass=PublishedMass(p,motor,frame['rocket_mass'],cg,frame['rocket_inertia_11'])
    mass.second+=engine['motor_inertia_11']
    if abs(motor.total_impulse_ns-cached('Total Impulse'))>.01 or abs(mass.at(0).mass_kg-cached('Rocket Loaded Mass'))>.002:
        raise ValueError('Archived source or mass convention changed')
    # The rear section and fin projection overlap by 22 mm. This review
    # adapter retains their component contributions without modifying the
    # desktop project's geometry validation or representing interference.
    aero=ConstantDrag(p)
    aero.components=stability_components(dict(b,transition_position_m=tip-tail['position'],
                                               transition_length_m=tail['length'],aft_diameter_m=2*tail['bottom_radius']))
    aero.normal_gradient=sum(g for g,_ in aero.components)
    aero.cp_m=sum(g*x for g,x in aero.components)/aero.normal_gradient
    weather=json.loads(weather_path.read_text())
    verify_fingerprint(weather)
    hourly=weather['hourly']
    runs=[]
    for hour in (10,8,12,None):
        if hour is None:
            t='2026-07-26T10:00'
            ground=cached('Launch Site Surface Elevation')
            speed,direction=cached('Surface Wind Speed'),cached('Surface Wind Direction')
            pressure,temp=cached('Surface Pressure'),cached('Surface Temperature')
        else:
            t='2025-07-26T%02d:00'%hour
            i=hourly['time'].index(t)
            ground=site['elevation']['value']
            speed,direction=hourly['wind_speed_10m'][i],hourly['wind_direction_10m'][i]
            pressure,temp=hourly['surface_pressure'][i],hourly['temperature_2m'][i]+273.15
        p['launch'].update(altitude_m=ground,ground_pressure_pa=100*pressure,
                           temperature_k=temp+.0065*ground,temperature_offset_k=0.)
        p['wind'].update(mode='constant',speed_m_s=speed,direction_deg=direction,gust_enabled=False)
        validate_project(p)
        models=replace(build_models(p),mass=mass,aerodynamics=aero)
        flight=integrate_flight(p,motor,models=models,retain_samples=False,ascent_only=True)
        if flight['status']!='apogee':raise ValueError(flight['status'])
        runs.append(dict(weather_utc=t+'Z',source='ERA5' if hour is not None else 'cached ICON',
                         surface_speed_m_s=speed,from_deg=direction,site_elevation_m=ground,
                         pressure_hpa=pressure,temperature_k=temp,apogee_m=flight['summary']['apogee_m']))
    from tools.historical_weather import forecast_ascent
    p['launch'].update(altitude_m=site['elevation']['value'],ground_pressure_pa=None,temperature_k=288.15)
    time_checks=[]
    for hour in (8,10,12):
        candidate,meta=forecast_ascent('valkyrie',f'2025-07-26T{hour:02d}:00',p,motor,aero,mass)
        time_checks.append(dict(utc=meta['weather_utc'],apogee_m=candidate['apogee_m']))
        if hour==10:
            summary=candidate
            card.update(meta)
    card.update(kind='ascent',observed_m=float(np.nanmax(trace['altitude'])),summary_apogee_m=2098.02,
                predicted_m=summary['apogee_m'],airframe_mass_kg=frame['rocket_mass'],cg_from_tip_m=cg,
                altitude_datum='AGL inferred from launch samples near zero',
                thrust_source=source.name,time_sensitivity=time_checks,
                surface_control_sha256=weather['sha256'],surface_sensitivity=runs,recovery='仅复算上升段',
                altimeter='flightInfo_merged.csv',limitation='原始峰值 2059.02 m 与摘要 2098.02 m 冲突。'
                '假设当地中午，用 GFS 预报，示例缓存气象错年。尾段与尾翼重叠干涉未建模。')
    return summary
