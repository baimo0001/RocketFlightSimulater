"""Read frozen UTC profiles from NCEP GFS via Open-Meteo. No measured wind."""
from dataclasses import replace
from datetime import datetime
import json
import math
import numpy as np

from rocket.models import build_models
from rocket.project import validate_project
from rocket.kernel import integrate_flight
from tools.public_flight_validation import Weather
from tools.rules_dataset import DATA,verify_fingerprint


def wind_components(speed,coming_from):
    direction=math.radians(coming_from)
    return -speed*math.sin(direction),-speed*math.cos(direction)


def snapshot(name,utc,ground):
    data=json.loads((DATA.parent/'review'/(name+'_gfs.json')).read_text())
    verify_fingerprint(data)
    h=data['hourly']
    if data['utc_offset_seconds']!=0 or data['hourly_units']['wind_speed_10m']!='m/s':
        raise ValueError('Forecast units changed')
    wanted=datetime.fromisoformat(utc)
    times=[(datetime.fromisoformat(s)-wanted).total_seconds() for s in h['time']]
    if not min(times)<=0<=max(times):raise ValueError('Time outside forecast')
    profiles=[]
    for i in range(len(times)):
        rows=[[ground,h['surface_pressure'][i]*100.,h['temperature_2m'][i]+273.15,
               *wind_components(h['wind_speed_10m'][i],h['wind_direction_10m'][i])]]
        for level in (950,925,900,850,800,700,600,500,400,300):
            key='_'+str(level)+'hPa'
            z=h['geopotential_height'+key][i]
            rows.append([6371000.*z/(6371000.-z),level*100.,h['temperature'+key][i]+273.15,
                         *wind_components(h['wind_speed'+key][i],h['wind_direction'+key][i])])
        profiles.append(rows)
    # Interpolate the horizontal components, never a direction in degrees.
    weights=[np.interp(0.,times,w) for w in np.eye(len(times))]
    levels=np.tensordot(weights,np.array(profiles),axes=1)
    table=np.vstack([levels[0],levels[1:][(levels[1:,0]>ground)&(levels[1:,1]<levels[0,1])]])
    if not np.isfinite(table).all() or not np.all(np.diff(table[:,0])>0):raise ValueError('Invalid profile')
    weather=Weather.__new__(Weather)
    weather.table=table
    return weather,dict(weather_utc=utc+'Z',weather='NCEP GFS (Open-Meteo)',weather_source=data['url'],
                        weather_sha256=data['sha256'],wind_type='archived_forecast')


def forecast_ascent(name,utc,project,motor,aero,mass):
    from copy import deepcopy
    p=deepcopy(project)
    ground=p['launch']['altitude_m']
    weather,metadata=snapshot(name,utc,ground)
    p['wind'].update(mode='table',gust_enabled=False,table=[
        [float(z-ground),float(east),float(north)] for z,_,_,east,north in weather.table])
    validate_project(p)
    models=replace(build_models(p),aerodynamics=aero,mass=mass,atmosphere=weather)
    flight=integrate_flight(p,motor,models=models,retain_samples=False,ascent_only=True)
    if flight['status']!='apogee' or flight['summary']['apogee_m']+ground>=weather.table[-1,0]:
        raise ValueError('Incomplete ascent or altitude outside forecast')
    return flight['summary'],metadata
