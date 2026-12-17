"""Pinned university flight records. Parse notebook literals, never run notebook code.

Only measured launch wind and a confirmed endpoint qualify for the PIT check.
An ERA5 profile alone cannot make a recovery track a surveyed landing.
"""
import argparse
import ast
import csv
from dataclasses import replace
from datetime import datetime,timezone
import hashlib
import json
import math
from pathlib import Path
import re
from types import MethodType
from zoneinfo import ZoneInfo

import numpy as np

from rocket.project import default_project,validate_project
from rocket.kernel import integrate_flight
from rocket.motor import build_motor
from rocket.models import build_models
from rocket.aerodynamics import ConstantDrag,DragEstimate
from rocket.dispersion_stats import prediction_ellipse,ellipse_coverage
from tools.rules_dataset import DATA,digest,write_json
from tools.public_flight_validation import PIN,PublishedMass,Weather,fixture,tangent_model,thrust
from tools.public_summary_validation import load_tables,simulate

OUTPUT=DATA.parent/'review'
ROOT_URL='https://raw.githubusercontent.com/RocketPy-Team/RocketPy/'+PIN+'/'
# Recorded maxima listed by the maintainers of each example, in m AGL.
OBSERVED=dict(andromeda=3443.,astra=3250.,camoes=3015.,cavour=2789.,erebus=3020.,genesis=2916.,
              juno3=3213.,lince=3587.,prometheus=3898.37)
CAUTIONS={
    'juno3':'气压计原始列单位标注与官方高度冲突。GNSS 结束时仍有明显下降速度。尾翼翼型未复现。',
    'lince':'仅复算载荷分离前的上升段。未按分离后的质量和重心推断落点。',
    'erebus':'尾段与尾翼投影重叠，适配器保留尾翼和轴向阻力表，未加入收缩段法向力。',
    'camoes':'仅复算未激活空气制动器的对照。原记录有主动控制，最高点差异不能归因于被测气动模型。',
    'prometheus':'主复算使用 2022 年对应时刻的 GFS 预报。示例使用 2023 年再分析气象，仅作对照。无现场风廓线。',
    'astra':'末条高度仍为 145 m，不能视为落地。',
    'cavour':'轨迹最后一条高度为 32 m，不能视为落地。',
    'genesis':'没有可确认的落地坐标。',
    'andromeda':'原始高度计末段存在异常值。引用公开记录的最高点。'
}


def pit(observation,points,measured_wind):
    if observation is None or not measured_wind:return None
    x=np.asarray(points,float)
    y=np.asarray(observation,float)
    if x.ndim!=2 or x.shape[1]!=2 or y.shape!=(2,) or not np.isfinite(x).all() or not np.isfinite(y).all():
        raise ValueError('Invalid landing population')
    ellipse=prediction_ellipse(x)
    if not ellipse or not ellipse.get('predictive'):return None
    def midrank(v,at):
        return float((np.count_nonzero(v<at)+.5*np.count_nonzero(v==at))/len(v))
    return dict(east_pit=midrank(x[:,0],y[0]),north_pit=midrank(x[:,1],y[1]),
                radial_pit=midrank(np.linalg.norm(x,axis=1),np.linalg.norm(y)),
                covered=bool(ellipse_coverage(ellipse,y[None,:])),samples=len(x))


def pit_summary(cards):
    available=[c['pit'] for c in cards if c['pit'] is not None]
    edges=np.linspace(0.,1.,11)
    summary=dict(n=len(available),bin_edges=edges.tolist(),coverage=None)
    for axis in ('east_pit','north_pit','radial_pit'):
        summary[axis]=np.histogram([v[axis] for v in available],edges)[0].tolist()
    if available:summary['coverage']=sum(v['covered'] for v in available)/len(available)
    return summary


def check_support(card,summary):
    """Record observed exclusions without inventing a missing paired trajectory."""
    from rocket.risk import BASE,features,frozen_rules
    rule=frozen_rules()
    values=features(summary,{})
    card['rules_sha256']=rule['sha256']
    card['outside']={k:values[k] for k in BASE if values[k] is not None
                     and not rule['bounds'][k][0]<=values[k]<=rule['bounds'][k][1]}
    card['risk_reason']='outside' if card['outside'] else 'missing_paired_trajectories'


def valetudo_sensitivity():
    # Values explicitly listed in the notebook, including the inactive wind.
    # No tuning against the summary. Air speed/direction are counterfactual.
    from tools.review_features import table
    rows=[]
    for speed in (0.,1.):
        for delay in (.5,1.,1.5):
            result=simulate(load_tables(),False,wind=dict(speed_m_s=speed,direction_deg=0.),lag=delay)
            rows.append(dict(speed_m_s=speed,from_deg=0.,delay_s=delay,apogee_m=result['apogee_m'],
                             distance_m=result['distance_m'],observed_summary_m=350.9,
                             signed_error_pct=100.*(result['distance_m']/350.9-1.)))
    table(OUTPUT/'valetudo_sensitivity.csv',rows)


def source_calls(code):
    root=ast.parse(re.sub(r'^%.*','',code,flags=re.M))
    calls=sorted([x for x in ast.walk(root) if isinstance(x,ast.Call)],key=lambda x:x.lineno)
    def get(label):
        call=next(c for c in calls if ast.unparse(c.func).split('.')[-1]==label)
        result={}
        for key,x in [(k.arg,k.value) for k in call.keywords]+list(enumerate(call.args)):
            try:result[key]=ast.literal_eval(x)
            except (ValueError,TypeError):continue
        return result
    return get


def profile(file,env):
    from netCDF4 import Dataset,date2num
    from scipy.interpolate import RegularGridInterpolator
    date=datetime(*env['date'],tzinfo=ZoneInfo(env['timezone'])).astimezone(timezone.utc).replace(tzinfo=None)
    with Dataset(file) as data:
        tm=data['valid_time'] if 'valid_time' in data.variables else data['time']
        hours=np.array(tm[:],float)
        target=date2num(date,tm.units)
        if not np.isclose(hours,target,atol=.5,rtol=0).any():raise ValueError('Weather timestamp not available')
        t=int(abs(hours-target).argmin())
        levels=np.array(data['pressure_level' if 'pressure_level' in data.variables else 'level'][:],float)
        axes=tuple(np.array(data[k][:],float) for k in ['latitude','longitude'])
        coords=[[env['latitude'],env['longitude']]]
        def query(k):
            values=np.moveaxis(np.asarray(data[k][t,:,:,:],float),0,-1)
            return RegularGridInterpolator(axes,values)(coords)[0]
        g=query('z')/9.80665
        table=np.column_stack([6371000.*g/(6371000.-g),levels*100,query('t'),query('u'),query('v')])
        if not np.isfinite(table).all():raise ValueError('Missing weather values')
    weather=Weather.__new__(Weather)
    weather.table=table[np.argsort(table[:,0])]
    return weather,date.isoformat()+'Z'


def replay_ascent(name,code,local,card):
    get=source_calls(code)
    env=get('Environment')
    if 'date' not in env:env.update(get('set_date'))
    weather_file=local(get('set_atmospheric_model')['file'])
    weather,utc=profile(weather_file,env)
    p=default_project()
    p['solver'].update(max_time_s=120.,max_step_s=.04)
    p['attitude']['mode']='B'
    b=p['body']
    r=get('Rocket')
    m=get('GenericMotor' if name=='prometheus' else 'SolidMotor')
    n=get('add_nose')
    if n['kind'].lower().replace(' ','')!='vonkarman':raise ValueError('Unsupported nose')
    f=get('add_trapezoidal_fins')
    a=get('add_motor')
    ax=a.get('position',a.get(1))
    tip=n['position']
    nozzle=ax+m.get('nozzle_position',0.)
    length=max(tip-nozzle,tip-f['position']+f['root_chord'])
    try:tail=get('add_tail')
    except StopIteration:tail=None
    if tail:length=max(length,tip-tail['position']+tail['length'])
    cg=tip-r['center_of_mass_without_motor']
    b.update(length_m=length,diameter_m=2*r['radius'],nose_length_m=n['length'],fin_count=f['n'],
             fin_position_m=tip-f['position'],fin_root_m=f['root_chord'],fin_tip_m=f['tip_chord'],
             fin_span_m=f['span'],fin_sweep_m=f.get('sweep_length',f['root_chord']-f['tip_chord']),
             parts=[dict(name='Published dry mass',mass_kg=r['mass'],position_m=cg,length_m=0.,radius_m=r['radius'])])
    if tail and name!='erebus':
        b.update(transition_length_m=tail['length'],transition_position_m=tip-tail['position'],
                 aft_diameter_m=2*tail['bottom_radius'])
    source=local(m['thrust_source'])
    curve=np.asarray(thrust(source)) if source.suffix=='.eng' else np.loadtxt(source,delimiter=',')
    if name=='prometheus':
        fuel=m['propellant_initial_mass']
        xc=tip-ax-m['chamber_position']
        motor_length=m['chamber_height']
        diameter=m['chamber_radius']*2
    else:
        fuel=m['grain_number']*m['grain_density']*math.pi*m['grain_initial_height']*(
              m['grain_outer_radius']**2-m['grain_initial_inner_radius']**2)
        xc=tip-ax-m['grains_center_of_mass_position']
        motor_length=m['grain_initial_height']*m['grain_number']+m.get('grain_separation',0.)*(m['grain_number']-1)
        diameter=m['grain_outer_radius']*2
    if 'reshape_thrust_curve' in m:
        duration,impulse=m['reshape_thrust_curve']
        curve[:,0]*=duration/curve[-1,0]
        curve[:,1]=np.maximum(0.,curve[:,1])
        curve[:,1]*=impulse/np.trapz(curve[:,1],curve[:,0])
        card['curve_note']='采用示例声明的时长及积分，去除负读数。'
    if curve[0,1]!=0:
        curve[:,0]+=1e-6
        curve=np.vstack([[0.,0.],curve])
    if curve[-1,1]!=0:curve=np.vstack([curve,[curve[-1,0]+1e-6,0.]])
    p['motor'].update(mode='curve',curve=curve.tolist(),dry_mass_kg=max(1e-10,m['dry_mass']),
        position_m=xc if m['dry_mass']<1e-9 else tip-ax-m.get('center_of_dry_mass_position',m.get('chamber_position',0.)),
        propellant_mass_kg=fuel,propellant_position_m=xc,length_m=motor_length,diameter_m=diameter,nozzle_position_m=tip-nozzle)
    p['recovery'].update(mode='none')
    flight=get('Flight')
    buttons=get('set_rail_buttons')
    ground=env['elevation']
    p['launch'].update(altitude_m=ground,rail_length_m=flight['rail_length']-(buttons.get('upper_button_position',buttons.get(0))-nozzle),
                       rail_tilt_deg=90.-flight['inclination'],rail_azimuth_deg=flight['heading'],variable_gravity=False)
    table=[[float(h-ground),float(u),float(v)] for h,_,_,u,v in weather.table if ground<h<=ground+20000.]
    table.insert(0,[0.,weather.interpolate(ground,3),weather.interpolate(ground,4)])
    p['wind'].update(mode='table',table=table,gust_enabled=False)
    validate_project(p)
    motor=build_motor(p)
    aero=ConstantDrag(p)
    # For a von Karman nose the integral of cross section is half A_base L.
    aero.components=((2.,n['length']/2.),*aero.components[1:])
    aero.normal_gradient=sum(g for g,x in aero.components)
    aero.cp_m=sum(g*x for g,x in aero.components)/aero.normal_gradient
    if name=='prometheus':
        off=np.array([[.15,.422],[.45,.38],[.77,.32],[.82,.3],[.88,.3],[.94,.32],[.99,.37],
                      [1.04,.44],[1.24,.43],[1.33,.42],[1.49,.39]])
        on=off.copy()
        on[:,1]*=1.02
    else:
        def drag(key):
            file=local(r.get(key,'../../data/rockets/juno3/drag_curve.csv'))
            arr=np.genfromtxt(file,delimiter=',')
            return arr[np.isfinite(arr).all(axis=1)]
        off,on=drag('power_off_drag'),drag('power_on_drag')
    def coefficients(self,mach,reynolds,powered=False):
        arr=on if powered else off
        value=float(np.interp(mach,arr[:,0],arr[:,1]))
        return DragEstimate(value,0.,0.,0.,0.,reynolds)
    aero.coefficients=MethodType(coefficients,aero)
    mass=PublishedMass(p,motor,r['mass'],cg,r['inertia'][0])
    card.update(weather=weather_file.name,weather_utc=utc,airframe_mass_kg=r['mass'],cg_from_tip_m=cg,
                thrust_source=source.name,wind_type='reanalysis',recovery='上升段截止于最高点',
                altimeter='示例标注的官方最高点 AGL',observed_m=OBSERVED[name],limitation=CAUTIONS[name])
    models=replace(build_models(p),aerodynamics=aero,mass=mass,atmosphere=weather)
    flight=integrate_flight(p,motor,models=models,retain_samples=False,ascent_only=True)
    if flight['status']!='apogee':raise ValueError(flight['status'])
    summary=flight['summary']
    if name=='prometheus':
        from tools.historical_weather import forecast_ascent
        card['notebook_weather_control']=dict(weather=weather_file.name,utc=utc,apogee_m=summary['apogee_m'])
        summary,metadata=forecast_ascent(name,'2022-06-24T15:17:16',p,motor,aero,mass)
        card.update(metadata)
    check_support(card,summary)
    return summary['apogee_m']


def archive_card(directory,row):
    path=directory/Path(row['notebook_at_fixed_revision']).name
    raw=path.read_bytes()
    sha=hashlib.sha1(b'blob %d\x00'%len(raw)+raw).hexdigest()
    if sha!=row['git_blob_sha1']:raise ValueError('Unexpected notebook')
    code='\n'.join(''.join(x.get('source',[])) for x in json.loads(raw)['cells'] if x['cell_type']=='code')
    name=path.stem.split('_')[0]
    card=dict(name=row['example'],source=row['notebook_at_fixed_revision'],notebook_sha1=sha,
              license='RocketPy MIT, see validation/rules_v2/public_sources/LICENSE_RocketPy',
              source_hashes={},airframe_mass_kg=None,cg_from_tip_m=None,thrust_source=None,weather=None,
              recovery=None,altimeter=None,uncertainty='未发现完整的联合测量不确定度记录',
              limitation=row['reason_or_result'],observed_m=None,predicted_m=None,confirmed_landing=False,
              landing_source=None,measured_wind=False,pit=None,risk='unassessed',kind='inventory',
              risk_reason='not_replayed',source_model=row['notebook_model'])
    def local(key):
        if not key.startswith('../../data/'):raise ValueError('Not an archived input')
        file=directory/key[6:]
        card['source_hashes'][key[6:]]=hashlib.sha256(file.read_bytes()).hexdigest()
        return file
    for key in sorted(set(re.findall(r'\.\./\.\./data/[^\s"\']+\.(?:eng|csv|nc)',code))):
        if (directory/key[6:]).is_file():local(key)
    if name in ('SEB','defiance','halcyon','hedy'):
        # Inventory only. Do not convert a different mass-flow model to
        # the current single-reservoir interface based on a thrust file.
        inventory={
            'SEB':(63.4,3.23,'test124_Thrust_Curve.csv','自定义气象',None),
            'defiance':(37.211,4.947-3.29,'Thrust_curve.csv','示例指定恒定风分量',None),
            'halcyon':(14.613,3.556-2.344,'engine_Halcyon_4thHotfire.eng',
                       'euroc_2023_all_windows.nc','altimeter_halcyon.csv'),
            'hedy':(None,None,'hedy_thrust_euroc_launch.csv','hedy_euroc_2025_weather_data.nc',None)}
        mass,cg,source,weather,altimeter=inventory[name]
        card.update(airframe_mass_kg=mass,cg_from_tip_m=cg,thrust_source=source,weather=weather,
                    altimeter=altimeter,recovery='未复算，缺少匹配的质量随时间变化模型。',
                    limitation=('液体动力记录缺少对应的多储罐质量适配器。' if name in ('SEB','hedy')
                                else '混合动力记录缺少对应的多源质量变化适配器。'))
        if name=='hedy':card['limitation']+='质量与重心由笔记本动态合成，未提取为定值。'
    if name in ('astra','cavour','juno3','halcyon'):
        card.update(landing_source='存在 GNSS 记录，末条数据不等于确认落地。')
    if name=='camoes':
        card.update(landing_source='GNSS 终止于高度记录末端附近，有恢复位置候选，缺确认事件。')
    if name=='prometheus':
        file=local('../../data/rockets/prometheus/2022-06-24-serial-5115-flight-0001-TeleMetrum.csv')
        with file.open() as f:track=list(csv.DictReader(f))
        fix=[r for r in track if r['state_name'].strip()=='landed' and int(r['locked']) and int(r['nsat'])>=4]
        card.update(confirmed_landing=bool(fix),landing_source='TeleMetrum landed 状态，要求 GNSS 锁定且卫星数不小于 4。')
        if fix:
            card.update(landing_fix_count=len(fix),
                        observed_distance_m=float(np.median([float(r['pad_dist']) for r in fix])),
                        landing_source=card['landing_source']+' 取记录中 pad_dist 的中位数。')
    if name in OBSERVED:
        card.update(kind='ascent')
        card['predicted_m']=replay_ascent(name,code,local,card)
    elif name in ('bella','ndrt'):
        p,weather,record,mass=fixture(name)
        models=replace(build_models(p),atmosphere=weather,mass=mass,aerodynamics=tangent_model(p,False))
        flight=integrate_flight(p,build_motor(p),models=models,retain_samples=False,ascent_only=True)
        if flight['status']!='apogee':raise ValueError(flight['status'])
        check_support(card,flight['summary'])
        card.update(kind='ascent',observed_m=float(np.max(record[:,1])),predicted_m=flight['summary']['apogee_m'],
                    airframe_mass_kg=p['body']['parts'][0]['mass_kg'],cg_from_tip_m=p['body']['parts'][0]['position_m'],
                    thrust_source=name+'_motor.eng',weather='ERA5',wind_type='reanalysis',altimeter=name+'_flight.csv',
                    recovery='仅比较高度计 AGL 最高点',limitation='无确认落地坐标，静态再分析气象。')
    elif name=='valetudo':
        report=simulate(load_tables(),False)
        check_support(card,report['features'])
        card.update(kind='summary',observed_m=860.,predicted_m=report['apogee_m'],airframe_mass_kg=8.257,cg_from_tip_m=1.134,
                    thrust_source='keron_thrust_curve.csv',weather='示例实际使用无风，未启用再分析。',recovery='顶点后 1 s，瞬时充气',
                    altimeter='原始飞行记录已丢失，仅有公开摘要。',confirmed_landing=True,
                    landing_source='摘要报告水平距离 350.9 m，未提供实测风廓线。',
                    predicted_distance_m=report['distance_m'],observed_distance_m=350.9,
                    limitation='实测落点距离经过取整，未复现传感器噪声与开伞延迟分布。')
    elif name=='valkyrie':
        from tools.valkyrie_review import replay
        check_support(card,replay(local,raw,card,OUTPUT/'valkyrie_era5.json'))
    if card['predicted_m'] is not None:
        card['signed_error_pct']=100.*(card['predicted_m']/card['observed_m']-1.)
    return card


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--source',type=Path,required=True)
    args=parser.parse_args()
    cards=[]
    with (DATA/'rocketpy_examples.csv').open() as f:
        for row in csv.DictReader(f):
            try:
                card=archive_card(args.source,row)
                cards.append(card)
                print(row['example'],card.get('signed_error_pct'),flush=True)
            except Exception as exc:
                print(row['example'],type(exc).__name__,str(exc)[:150],flush=True)
    if len(cards)!=17:raise RuntimeError('Incomplete record index')
    result=dict(commit=PIN,cards=cards,pit_summary=pit_summary(cards))
    valetudo_sensitivity()
    result['sha256']=digest(result)
    write_json(OUTPUT/'flight_cards.json',result)


if __name__=='__main__':main()
