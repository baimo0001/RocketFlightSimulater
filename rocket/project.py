import copy
import json
import math
from pathlib import Path
from .aerodynamics import AERO_DEFAULTS
from .geometry import GEOMETRY_DEFAULTS, NOSE_SHAPES, contraction

WIND_DEFAULTS = dict(mode='power', speed_m_s=0., direction_deg=0., reference_height_m=10.,
                     shear_exponent=.14, table=[], gust_enabled=False, gust_fraction=.15,
                     gust_tau_s=2., gust_step_s=.1, seed=12345)
ATTITUDE_DEFAULTS = dict(physics='standard', mode='B', freeze_speed_m_s=.5, max_step_s=.01,
    pitch_damping_factor=1., jet_damping_factor=1.,
    thrust_tilt_east_deg=0., thrust_tilt_north_deg=0.,
    thrust_offset_east_m=0., thrust_offset_north_m=0.)
MAIN_DEFAULTS = dict(enabled=False, mode='altitude', delay_s=0., deploy_altitude_m=80.,
                     area_m2=.12, drag_coefficient=1.2, inflation_time_s=.5, opening_coefficient=1.5)


class ProjectError(ValueError):
    """可向用户直接显示的参数或文件错误。"""


def default_project():
    from .launch_rules import default_profile
    return {
        'schema_version': 3, 'name': '演示demo单级模型火箭',
        'notes': '只供演示用。',
        'motor': {
            'mode': 'curve',
            'dry_mass_kg': .04, 'position_m': .75, 'propellant_position_m': .75,
            'propellant_mass_kg': .025,
            'length_m': .1, 'diameter_m': .024, 'nozzle_position_m':None, 'ejection_delay_s': None, 'ejection_delays_s': [],
            'curve': [[0, 0], [.05, 22], [.15, 18], [1.3, 16], [1.5, 0]],
            'grain': {'outer_diameter_m': .03, 'inner_diameter_m': .012,
                      'length_m': .05, 'count': 1, 'density_kg_m3': 1500.,
                      'burn_inner': True, 'burn_outer': False, 'burn_ends': False},
            'chamber_diameter_m': .032, 'chamber_length_m': .06,
            'throat_diameter_m': .004, 'expansion_ratio': 1.,
            'burn_a_mm_s': 2., 'burn_n': .3, 'pressure_min_mpa': .15,
            'pressure_max_mpa': 5., 'cstar_m_s': 1000., 'gamma': 1.2,
            'nozzle_efficiency': .9, 'ambient_pressure_pa': 101325.,
        },
        'body': {'diameter_m': .05, 'length_m': .85, 'nose_length_m': .18,
                 **AERO_DEFAULTS, **GEOMETRY_DEFAULTS,
                 'drag_coefficient': .5, 'fin_count': 3, 'fin_root_m': .15,
                 'fin_tip_m': .07, 'fin_span_m': .07, 'fin_sweep_m': .06,
                 'fin_position_m': .65,
                 'parts': [{'name': '头锥', 'mass_kg': .025, 'position_m': .11, 'length_m':.18, 'radius_m':.025},
                           {'name': '箭身', 'mass_kg': .08, 'position_m': .50, 'length_m':.67, 'radius_m':.025},
                           {'name': '尾翼', 'mass_kg': .015, 'position_m': .74, 'length_m':.15, 'radius_m':.025},
                           {'name': '载荷与回收', 'mass_kg': .06, 'position_m': .27, 'length_m':.10, 'radius_m':.025}]},
        'structure': {'pressure_pa': None,
                      'diameter_m': .032, 'thickness_m': .001, 'length_m': .06,
                      'density_kg_m3': 2700., 'allowable_stress_pa': 50e6,
                      'safety_factor': 2., 'bolt_count': 4,
                      'bolt_effective_area_m2': 8e-6, 'bolt_allowable_pa': 60e6},
        'launch': {'altitude_m': 0., 'rail_length_m': 1., 'temperature_k': 288.15,
                   'sea_level_pressure_pa': 101325., 'ground_pressure_pa':None,
                   'temperature_offset_k':0., 'variable_gravity':True,
                   'rail_tilt_deg':0., 'rail_azimuth_deg':0.},
        'wind':copy.deepcopy(WIND_DEFAULTS), 'attitude':dict(ATTITUDE_DEFAULTS),
        'montecarlo':{}, 'site_rules':default_profile(),
        'recovery': {'mode': 'apogee', 'delay_s': .5, 'deploy_altitude_m': 80.,
                     'area_m2': .12, 'drag_coefficient': 1.2, 'inflation_time_s':.5,
                     'opening_coefficient':1.5, 'main_replace_drogue':True,
                     'main':dict(MAIN_DEFAULTS)},
        'solver': {'output_step_s': .05, 'max_step_s': .04, 'rtol': 1e-7,
                   'atol':1e-9, 'method':'LSODA', 'max_time_s': 180.}
    }


def validate_project(p):
    if not isinstance(p, dict) or isinstance(p.get('schema_version'),bool) or p.get('schema_version') not in (1,2,3):
        raise ProjectError('项目版本不支持（需要 schema_version=1、2 或 3）')
    p = without_source_fields(p)

    def walk(value, template, path=''):
        if isinstance(template, dict):
            if not isinstance(value, dict):
                raise ProjectError(f'{path}：需要参数分组')
            for k, v in template.items():
                if k not in value:
                    raise ProjectError(f'{path}.{k}：缺少字段')
                walk(value[k], v, f'{path}.{k}'.strip('.'))
        elif isinstance(template, bool):
            if not isinstance(value, bool):
                raise ProjectError(f'{path}：需要布尔值')
        elif isinstance(template, (int, float)):
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise ProjectError(f'{path}：需要有限数值')
        elif isinstance(template, str) and not isinstance(value, str):
            raise ProjectError(f'{path}：需要文字')
        elif isinstance(template, list) and not isinstance(value, list):
            raise ProjectError(f'{path}：需要列表')
    walk(p, default_project())

    def positive(group, *keys, zero=False):
        for k in keys:
            v = p[group][k]
            if v < 0 or (not zero and v == 0):
                raise ProjectError(f'{group}.{k}：必须为' + ('非负数' if zero else '正数'))
    m, b, s, r, l, g = p['motor'], p['body'], p['structure'], p['recovery'], p['launch'], p['motor']['grain']
    for key in ['outer_diameter_m', 'length_m', 'density_kg_m3', 'count']:
        if g[key] <= 0:
            raise ProjectError(f'motor.grain.{key}：必须为正数')
    if g['count'] != int(g['count']):
        raise ProjectError('motor.grain.count：段数必须为正整数')
    if not 0 <= g['inner_diameter_m'] < g['outer_diameter_m']:
        raise ProjectError('motor.grain.inner_diameter_m：内径必须小于外径且不能为负')
    if not any(g[k] for k in ['burn_inner', 'burn_outer', 'burn_ends']) or (g['burn_inner'] and not g['inner_diameter_m']):
        raise ProjectError('motor.grain：需要有效可燃表面，中空燃烧需要正内径')
    if g['outer_diameter_m'] >= m['chamber_diameter_m'] or g['length_m']*g['count'] > m['chamber_length_m']:
        raise ProjectError('motor.grain：药柱必须适配燃烧室并保留正自由容积')
    positive('motor', 'dry_mass_kg', 'propellant_mass_kg', 'throat_diameter_m', 'burn_a_mm_s',
             'cstar_m_s', 'pressure_min_mpa', 'pressure_max_mpa', 'ambient_pressure_pa')
    if m['mode'] not in ['curve', 'computed']:
        raise ProjectError('motor.mode：只能为 curve 或 computed')
    if not 0 <= m['burn_n'] < 1 or not 1 < m['gamma'] <= 1.67:
        raise ProjectError('motor：需要 0≤燃速指数<1、1<比热比≤1.67')
    if m['expansion_ratio'] < 1 or not 0 < m['nozzle_efficiency'] <= 1:
        raise ProjectError('motor：膨胀比须≥1，喷管效率须在 (0,1]')
    if m['pressure_min_mpa'] >= m['pressure_max_mpa']:
        raise ProjectError('motor：压力有效区间上下限颠倒')
    positive('body', 'diameter_m', 'length_m', 'nose_length_m', 'fin_root_m', 'fin_tip_m', 'fin_span_m')
    positive('body', 'drag_coefficient', 'fin_sweep_m', zero=True)
    positive('body', 'transition_length_m', zero=True)
    if b['nose_shape'] not in NOSE_SHAPES:
        raise ProjectError('头锥形状须为圆锥、抛物线或半椭圆')
    for key in ('transition_position_m', 'aft_diameter_m'):
        value = b[key]
        if value is not None and (isinstance(value,bool) or not isinstance(value,(float,int)) or not math.isfinite(value) or value<0 or key=='aft_diameter_m' and value==0):
            raise ProjectError('收缩段位置须非负、后段直径须为正数，或留空')
    transition = contraction(b)
    aft_diameter = 2*transition.aft_radius_m if transition else b['diameter_m']
    if transition:
        if not b['nose_length_m'] <= transition.position_m or transition.end_m>b['length_m']+1e-12:
            raise ProjectError('收缩段须位于头锥之后，且末端不能超出整箭总长')
        if not 0 < aft_diameter < b['diameter_m']:
            raise ProjectError('启用收缩段时，后段直径须小于前段直径')
        if b['fin_position_m'] < transition.end_m-1e-12 and b['fin_position_m']+b['fin_root_m'] > transition.position_m+1e-12:
            raise ProjectError('尾翼根弦不能跨越收缩段；请放在前段或后段等径箭身上')
    positive('body', 'surface_roughness_m', 'powered_base_diameter_m', zero=True)
    positive('body', 'fin_thickness_m')
    positive('body', 'drag_scale')
    positive('body', 'launch_lug_outer_diameter_m','launch_lug_length_m')
    positive('body', 'launch_lug_inner_diameter_m','launch_lug_count',zero=True)
    if b['launch_lug_count'] != int(b['launch_lug_count']) or b['launch_lug_count'] > 8 or b['launch_lug_inner_diameter_m'] >= b['launch_lug_outer_diameter_m']:
        raise ProjectError('导轨凸起：数量须为0～8的整数，导管内径须小于外径')
    if b['drag_scale'] > 100:
        raise ProjectError('body.drag_scale：全局阻力倍率 k 须在 (0,100]')
    kstd=b['drag_scale_std']
    if kstd is not None and (isinstance(kstd,bool) or not isinstance(kstd,(int,float)) or not math.isfinite(kstd) or kstd<0):
        raise ProjectError('k 标准差须为有限非负数或留空')
    if b['drag_model'] not in ('constant', 'geometry'):
        raise ProjectError('body.drag_model：请选择 constant 或 geometry')
    if b['fin_profile'] not in ('square', 'rounded', 'airfoil'):
        raise ProjectError('body.fin_profile：请选择 square、rounded 或 airfoil')
    if (b['surface_roughness_m'] > .01 or b['fin_thickness_m'] > min(b['fin_root_m'], b['fin_tip_m'])
            or b['powered_base_diameter_m'] > aft_diameter):
        raise ProjectError('气动几何：粗糙度须≤10 mm，翼厚不能大于弦长，发动机尾部直径不能大于箭体直径')
    if b['nose_length_m'] >= b['length_m'] or b['fin_position_m'] < b['nose_length_m'] or b['fin_position_m']+b['fin_root_m'] > b['length_m']:
        raise ProjectError('body：头锥或尾翼位置超出箭体范围')
    if b['fin_count'] not in [3, 4]:
        raise ProjectError('body.fin_count：支持 3 或 4 片尾翼')
    if not b['parts']:
        raise ProjectError('body.parts：至少需要一个干质量部件（不含发动机）')
    for i, part in enumerate(b['parts']):
        if not isinstance(part, dict) or not isinstance(part.get('name'), str):
            raise ProjectError(f'body.parts[{i}]：部件格式错误')
        for k in ['mass_kg', 'position_m', 'length_m', 'radius_m']:
            if k not in part and k in ('length_m','radius_m'):
                continue
            v = part.get(k)
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0:
                raise ProjectError(f'body.parts[{i}].{k}：需要有限非负数')
        if part['position_m'] > b['length_m']:
            raise ProjectError(f'body.parts[{i}].position_m：超出箭体长度')
    for k in ['position_m', 'propellant_position_m']:
        if not 0 <= m[k] <= b['length_m']:
            raise ProjectError(f'motor.{k}：超出箭体长度')
    positive('structure', 'diameter_m', 'thickness_m', 'length_m', 'density_kg_m3',
             'allowable_stress_pa', 'safety_factor', 'bolt_count', 'bolt_effective_area_m2', 'bolt_allowable_pa')
    if s['bolt_count'] != int(s['bolt_count']) or s['safety_factor'] < 1:
        raise ProjectError('structure：连接件数量须为整数，安全系数须≥1')
    if s['pressure_pa'] is not None and (isinstance(s['pressure_pa'], bool) or not isinstance(s['pressure_pa'], (int, float)) or not math.isfinite(s['pressure_pa']) or s['pressure_pa'] <= 0):
        raise ProjectError('structure.pressure_pa：须为正压力或空值')
    if r['mode'] not in ['none', 'apogee', 'altitude', 'motor_delay']:
        raise ProjectError('recovery.mode：不支持的开伞模式')
    positive('recovery', 'area_m2', 'drag_coefficient')
    positive('recovery', 'delay_s', 'deploy_altitude_m', zero=True)
    positive('recovery', 'inflation_time_s', zero=True)
    positive('recovery', 'opening_coefficient')
    main = r['main']
    if main['enabled'] and r['mode']=='none':
        raise ProjectError('双伞回收需要先启用首伞；单伞使用首伞设置')
    if main['mode'] not in ('apogee','altitude','motor_delay'):
        raise ProjectError('主伞触发方式无效')
    for key in ('area_m2','drag_coefficient','opening_coefficient'):
        if main[key] <= 0: raise ProjectError('主伞 '+key+' 必须为正数')
    for key in ('delay_s','deploy_altitude_m','inflation_time_s'):
        if main[key] < 0: raise ProjectError('主伞 '+key+' 不能为负数')
    delay = m['ejection_delay_s']
    if delay is not None and (isinstance(delay,bool) or not isinstance(delay,(int,float)) or not math.isfinite(delay) or delay < 0):
        raise ProjectError('发动机延时须为有限非负秒数或留空')
    if (r['mode']=='motor_delay' or main['enabled'] and main['mode']=='motor_delay') and delay is None:
        raise ProjectError('发动机延时触发需要先选择 .eng 延时或手动填写延时秒数')
    positive('motor','length_m','diameter_m')
    nozzle=m['nozzle_position_m']
    if nozzle is not None and (isinstance(nozzle,bool) or not isinstance(nozzle,(int,float)) or not math.isfinite(nozzle) or not 0<=nozzle<=b['length_m']+m['length_m']):
        raise ProjectError('喷口位置须为头尖起的有效非负坐标，留空假定在箭尾')
    if not -500 <= l['altitude_m'] <= 19000 or not 250 <= l['temperature_k'] <= 320:
        raise ProjectError('launch：海拔范围 -500~19000 m，海平面温度范围 250~320 K')
    positive('launch', 'rail_length_m', zero=True)
    positive('launch', 'sea_level_pressure_pa')
    if not -60 <= l['temperature_offset_k'] <= 60 or not 200 <= l['temperature_k']+l['temperature_offset_k'] <= 360:
        raise ProjectError('温度偏差超出模型范围')
    if l['ground_pressure_pa'] is not None and (isinstance(l['ground_pressure_pa'],bool) or not isinstance(l['ground_pressure_pa'],(int,float)) or not math.isfinite(l['ground_pressure_pa']) or not 1000 <= l['ground_pressure_pa'] <= 120000):
        raise ProjectError('地面气压范围 1～120 kPa，留空沿用海平面基准压力')
    if not 0 <= l['rail_tilt_deg'] <= 20 or not 0 <= l['rail_azimuth_deg'] <= 360:
        raise ProjectError('导轨倾角范围 0～20°，方位角范围 0～360°')
    wind = p['wind']
    if wind['mode'] not in ('constant','power','table') or not 0 <= wind['speed_m_s'] <= 100 or not 0 <= wind['direction_deg'] <= 360:
        raise ProjectError('风场模式、风速或来向无效')
    if not .1 <= wind['reference_height_m'] <= 1000 or not 0 <= wind['shear_exponent'] <= 1:
        raise ProjectError('测风高度须为 0.1～1000 m，风切指数须为 0～1')
    if not 0 <= wind['gust_fraction'] <= 2 or not .1 <= wind['gust_tau_s'] <= 60 or not .01 <= wind['gust_step_s'] <= 1:
        raise ProjectError('阵风强度、相关时间或采样步长无效')
    if int(wind['seed']) != wind['seed'] or not 0 <= wind['seed'] < 2**32:
        raise ProjectError('风场种子须为 32 位非负整数')
    last = -1.
    for row in wind['table']:
        if not isinstance(row,(tuple,list)) or len(row)!=3 or any(isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) for v in row):
            raise ProjectError('高空风表每行须为高度、东风速、北风速')
        if not last < row[0] <= 20000 or max(abs(row[1]),abs(row[2])) > 100:
            raise ProjectError('高空风表高度须非负且严格递增，风速绝对值须≤100 m/s')
        last=row[0]
    if wind['mode']=='table' and not wind['table']:
        raise ProjectError('高空风表不能为空')
    attitude=p['attitude']
    from .compatibility import LABELS
    if attitude['physics'] not in LABELS:
        raise ProjectError('未知物理模型')
    if attitude['physics']=='openrocket23' and attitude['mode']!='B':
        raise ProjectError('OpenRocket 兼容模式需选择 B 档')
    if attitude['mode'] not in ('A','B','fixed'):
        raise ProjectError('姿态模式须为 A 或 B，fixed 仅用于旧项目兼容')
    if not 0 < attitude['freeze_speed_m_s'] <= 10 or not .0001 <= attitude['max_step_s'] <= .1:
        raise ProjectError('姿态冻结速度或最大步长无效')
    for key in ('pitch_damping_factor','jet_damping_factor'):
        if not 0 <= attitude[key] <= 20: raise ProjectError('姿态阻尼参数范围 0～20')
    for key in ('thrust_tilt_east_deg','thrust_tilt_north_deg'):
        if abs(attitude[key])>10: raise ProjectError('推力偏角绝对值须≤10°')
    for key in ('thrust_offset_east_m','thrust_offset_north_m'):
        if abs(attitude[key])>b['diameter_m']/2: raise ProjectError('推力偏心不能超出箭体半径')
    positive('solver', 'output_step_s', 'max_step_s', 'rtol', 'max_time_s')
    q = p['solver']
    if q['method'] not in ('RK45','DOP853','LSODA','Radau') or not 1e-12 <= q['atol'] <= 1e-3:
        raise ProjectError('积分方法或绝对容差无效')
    if q['max_time_s']/q['output_step_s'] > 300000 or q['max_time_s']/q['max_step_s'] > 1000000:
        raise ProjectError('solver：采样/步长过密，请减少仿真时间或增大步长')
    if not 1e-10 <= q['rtol'] <= .001:
        raise ProjectError('solver.rtol：范围 1e-10~1e-3')
    if p['montecarlo']:
        from .dispersion import validate_config
        validate_config(p['montecarlo'])
    from .launch_rules import validate_profile
    validate_profile(p['site_rules'])
    if 'flight_calibration' in p:
        from .launch_rules import validate_calibration_envelope
        validate_calibration_envelope(p['flight_calibration'])


def load_project(path):
    try:
        p = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    except (OSError, ValueError) as e:
        raise ProjectError(f'无法读取项目：{e}') from e
    validate_project(p)
    return without_source_fields(p)


def without_source_fields(project):
    """Migrate only newly introduced fields; missing original inputs stay errors."""
    updated = dict(project)
    legacy = project.get('schema_version',1)==1
    updated['schema_version']=3
    if isinstance(project.get('body'), dict):
        updated['body'] = {**AERO_DEFAULTS, **GEOMETRY_DEFAULTS, **project['body']}
    for group in ('motor', 'structure'):
        if not isinstance(project.get(group), dict):
            continue
        updated[group] = dict(project[group])
        updated[group].pop('source', None)
    if isinstance(updated.get('motor'),dict):
        updated['motor']={'length_m':.1,'diameter_m':.024,'nozzle_position_m':None,'ejection_delay_s':None,
                          'ejection_delays_s':[],**updated['motor']}
    if isinstance(updated.get('launch'),dict):
        updated['launch']={'ground_pressure_pa':None,'temperature_offset_k':0.,
             'variable_gravity':not legacy,'rail_tilt_deg':0.,'rail_azimuth_deg':0.,**updated['launch']}
    for key,defaults in [('wind',{**copy.deepcopy(WIND_DEFAULTS),**({'mode':'constant'} if legacy else {})}),
                         ('attitude',{**ATTITUDE_DEFAULTS,'mode':'fixed' if legacy else 'A'})]:
        value=project.get(key,{})
        updated[key]={**defaults,**value} if isinstance(value,dict) else value
    updated.setdefault('montecarlo',{})
    if 'site_rules' not in updated:
        from .launch_rules import default_profile
        updated['site_rules']=default_profile()
    elif isinstance(updated['site_rules'],dict) and updated['site_rules'].get('version')==1:
        from .launch_rules import migrate_profile
        updated['site_rules']=migrate_profile(updated['site_rules'])
    if isinstance(updated.get('recovery'),dict):
        updated['recovery']={'inflation_time_s':0. if legacy else .5,'opening_coefficient':1.5,
                             'main_replace_drogue':True,**updated['recovery']}
        main=updated['recovery'].get('main',{})
        updated['recovery']['main']={**MAIN_DEFAULTS,**main} if isinstance(main,dict) else main
    if isinstance(updated.get('solver'),dict):
        updated['solver']={'method':'RK45' if legacy else 'LSODA','atol':1e-9,**updated['solver']}
    return updated


def save_project(p, path):
    validate_project(p)
    target = Path(path)
    temp = target.with_suffix(target.suffix+'.tmp')
    temp.write_text(json.dumps(without_source_fields(p), ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')
    temp.replace(target)
