"""Bounded OpenRocket 23.09 import, with an explicit MVP compatibility report."""
import hashlib
import io
import json
import math
from pathlib import Path
import zipfile
from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException
from .project import ProjectError, default_project, validate_project
from .motor import read_eng, build_motor
from .mass import MassModel
from . import APP_NAME


def motor_search_paths(project_file, additional=()):
    """Search the new and prior document directories without moving user data."""
    docs = Path.home() / 'Documents'
    return [docs / APP_NAME / 'motors', docs / 'NebulaRocket' / 'motors',
            Path(project_file).parent, *additional]


MAX_BYTES = 24 * 1024 * 1024
MAX_POINTS = 100000
# Read from ExternalComponent.Finish in the installed OpenRocket 23.09 JAR.
ROUGHNESS = dict(rough=500e-6, roughunfinished=250e-6, unfinished=150e-6,
                 normal=60e-6, smooth=20e-6, optimum=5e-6, polished=2e-6,
                 finishpolished=.5e-6, mirror=0.)
SUPPORTED = {'stage', 'nosecone', 'bodytube', 'trapezoidfinset', 'parachute', 'masscomponent'}
ALIASES = {
    'time_s': ('时间', 'Time'), 'altitude_m': ('高度', 'Altitude'),
    'velocity_m_s': ('垂直速度', 'Vertical velocity'), 'speed_m_s': ('总速度', 'Total velocity'),
    'distance_m': ('横向跨距', 'Lateral distance'), 'mass_kg': ('质量', 'Mass'),
    'cg_m': ('CG 重心位置', 'CG location'), 'alpha_rad': ('攻角', 'Angle of attack'),
    'mach': ('马赫数', 'Mach number'), 'wind_m_s': ('风速', 'Wind velocity'),
}


def read_document(path):
    try:
        with Path(path).open('rb') as stream:
            data = stream.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise ProjectError('ORK文件超过24 MiB读取上限')
        if data.startswith(b'PK'):
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                items = archive.infolist()
                if len(items) > 128 or sum(i.file_size for i in items) > MAX_BYTES:
                    raise ProjectError('ORK解压总体积超过24 MiB或文件数超过128')
                names = [i.filename for i in items]
                if len(names) != len(set(names)) or 'rocket.ork' not in names:
                    raise ProjectError('ORK压缩包须包含唯一的rocket.ork')
                with archive.open('rocket.ork') as stream:
                    data = stream.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise ProjectError('ORK XML超过读取上限')
        root = ElementTree.fromstring(data, forbid_dtd=True, forbid_entities=True, forbid_external=True)
        if root.tag != 'openrocket':
            raise ProjectError('文件根节点须为openrocket')
        if sum(1 for _ in root.iter()) > MAX_POINTS + 10000:
            raise ProjectError('ORK节点数量超过上限')
        return root, hashlib.sha256(data).hexdigest()
    except (OSError, ValueError, RuntimeError, NotImplementedError, zipfile.BadZipFile, ElementTree.ParseError, DefusedXmlException) as error:
        raise ProjectError('ORK读取失败：' + str(error)) from error


def number(node, tag, default=None):
    text = node.findtext(tag)
    if text is None:
        if default is not None:
            return default
        raise ProjectError('ORK缺少数值字段：' + node.tag + '/' + tag)
    try:
        value = float(text)
    except ValueError as error:
        raise ProjectError('ORK暂不支持自动尺寸字段：' + tag + '=' + text) from error
    if not math.isfinite(value):
        raise ProjectError('ORK数值必须有限：' + tag)
    return value


def reference_data(simulation):
    flight = simulation.find('flightdata')
    if flight is None:
        return None
    branches = flight.findall('databranch')
    if len(branches) != 1:
        raise ProjectError('离线对照只支持单个飞行数据分支')
    branch = branches[0]
    columns = branch.get('types', '').split(',')
    indices = {key: next((columns.index(name) for name in names if name in columns), None)
               for key, names in ALIASES.items()}
    if indices['time_s'] is None or indices['altitude_m'] is None:
        raise ProjectError('保存的仿真数据缺少可识别的时间或高度列')
    points, previous = {}, -math.inf
    for element in branch.findall('datapoint'):
        fields = (element.text or '').split(',')
        if len(fields) != len(columns):
            raise ProjectError('ORK时序列数不一致')
        row = {}
        for key, index in indices.items():
            if index is not None:
                value = float(fields[index])
                row[key] = value if math.isfinite(value) else None
        time = row['time_s']
        if time is None or time < 0 or time < previous or row['altitude_m'] is None:
            raise ProjectError('ORK时序需要非负、递增的时间与有限高度')
        previous = time
        # The 23.09 saver rounds times. Retain the final state at repeated times.
        points[time] = row
        if len(points) > MAX_POINTS:
            raise ProjectError('ORK时序超过100000个点')
    if len(points) < 2:
        raise ProjectError('ORK保存的时序不足两个点')
    rows = list(points.values())
    events = {e.get('type'): float(e.get('time')) for e in branch.findall('event')}
    if any(not math.isfinite(t) or t < 0 for t in events.values()):
        raise ProjectError('ORK事件时间须为有限非负数')
    attribute_map = dict(apogee_m='maxaltitude', apogee_time_s='timetoapogee',
                         max_speed_m_s='maxvelocity', rail_exit_speed_m_s='launchrodvelocity',
                         flight_time_s='flighttime')
    summary = {key: float(flight.get(name)) if flight.get(name) is not None else None
               for key, name in attribute_map.items()}
    if any(v is not None and not math.isfinite(v) for v in summary.values()):
        raise ProjectError('ORK仿真摘要含非有限数值')
    summary['distance_m'] = rows[-1].get('distance_m') if 'groundhit' in events else None
    if 'groundhit' not in events:
        summary['flight_time_s'] = None
    return dict(samples=rows, summary=summary, events=events, columns=columns,
                source_status=simulation.get('status', 'unknown'))


def compatibility_text(report):
    labels = dict(mapped='已映射', approximated='近似', discarded='丢弃', rejected='拒绝', required='待提供')
    lines = [f"兼容性覆盖评分 {report['fidelity_score']:.0f}/100"]
    lines.extend(f"{labels[row['status']]} · {row['item']} · {row['detail']}" for row in report['items'])
    return '\n'.join(lines)


def _import_ork(path, motor_directories=(), motor_record=None, simulation_index=0):
    """Return a report even when the supported MVP cannot construct a project."""
    root, digest = read_document(path)
    items = []
    def record(status, item, detail):
        items.append(dict(status=status, item=item, detail=detail))
    def finish(project=None, reference=None, motor_request=None):
        weights = {'mapped': 1., 'approximated': .5, 'discarded': .5, 'rejected': 0., 'required': 0.}
        score = 100 * sum(weights[r['status']] for r in items) / max(1, len(items))
        report = dict(items=items, fidelity_score=score,
                      score_definition='逐项兼容性覆盖率，直接映射1分、近似/丢弃0.5分、拒绝/待提供0分')
        if project is not None:
            project['ork_import'] = dict(source_name=Path(path).name, source_sha256=digest,
                                         report=report, reference=reference)
        return dict(project=project, report=report, reference=reference, motor_request=motor_request)
    rocket = root.find('rocket')
    if rocket is None:
        raise ProjectError('ORK缺少rocket节点')
    components = list(rocket.findall('.//subcomponents/*'))
    if len(components) > 256:
        raise ProjectError('ORK组件数量超过256个')
    if rocket.find('overridemass') is not None or rocket.find('overridecg') is not None:
        record('rejected', '整箭覆盖', 'MVP请将覆盖值放在单级或具体组件上')
    for component in components:
        if component.tag not in SUPPORTED:
            record('rejected', component.tag, 'MVP仅支持三种头锥、等径箭身、梯形尾翼、质量部件和降落伞')
        if component.find('overridecd') is not None:
            record('rejected', '覆盖阻力', 'MVP不支持组件Cd覆盖')
        if component.findtext('isflipped', 'false') != 'false' or number(component, 'radialposition', 0.) != 0.:
            record('rejected', '组件放置', 'MVP需要未翻转、轴线上放置的组件')
        if component.tag != 'trapezoidfinset' and number(component, 'instancecount', 1.) != 1.:
            record('rejected', '组件实例', 'MVP不支持重复组件阵列')
    stages = [c for c in components if c.tag == 'stage']
    if len(stages) != 1:
        record('rejected', '级数', '需要单级串联箭体')
    noses = [c for c in components if c.tag == 'nosecone']
    tubes = [c for c in components if c.tag == 'bodytube']
    fins = [c for c in components if c.tag == 'trapezoidfinset']
    if len(noses) != 1 or not tubes or len(fins) != 1:
        record('rejected', '构型', '需要一个头锥、等径箭身管和一组梯形尾翼')
    if any(r['status'] == 'rejected' for r in items):
        return finish()
    p = default_project()
    p['name'] = rocket.findtext('name', Path(path).stem)
    p['body']['parts'] = []
    p['attitude']['mode'] = 'B'
    p['body'].update(drag_model='geometry', launch_lug_count=0)
    nose, fin = noses[0], fins[0]
    shape = nose.findtext('shape')
    if shape not in ('conical', 'parabolic', 'ellipsoid') or (shape == 'parabolic' and number(nose, 'shapeparameter', 1.) != 1.):
        record('rejected', '头锥', 'MVP支持圆锥、全抛物线和半椭球')
        return finish()
    positions, lengths = {}, {}
    def locate(parent, origin, parent_length):
        cursor = 0.
        for node in parent.findall('subcomponents/*'):
            length = number(node, 'length', number(node, 'rootchord', 0.))
            position = node.find('axialoffset')
            if position is None:
                position = node.find('position')
            method = position.get('method', position.get('type', 'after')) if position is not None else 'after'
            offset = float(position.text) if position is not None else 0.
            if not math.isfinite(offset) or length < 0:
                raise ProjectError('ORK组件位置须有限且长度非负')
            if method == 'absolute':
                start = offset
            elif method == 'top':
                start = origin + offset
            elif method == 'bottom':
                start = origin + parent_length - length + offset
            elif method == 'middle':
                start = origin + (parent_length-length)/2 + offset
            elif method == 'after':
                start = origin + cursor + offset
            else:
                raise ProjectError('MVP不支持轴向定位方式：'+method)
            positions[id(node)], lengths[id(node)] = start, length
            cursor = start-origin+length
            locate(node, start, length)
    locate(rocket, 0., 0.)
    if abs(positions[id(nose)]) > 1e-8:
        record('rejected', '头锥位置', 'MVP需要头锥尖端位于整箭原点')
    diameter = 2*number(nose, 'aftradius')
    ordered = sorted(tubes, key=lambda t: positions[id(t)])
    end = number(nose, 'length')
    for tube in ordered:
        if abs(2*number(tube, 'radius')-diameter) > 1e-8 or abs(positions[id(tube)]-end) > 1e-8:
            record('rejected', '箭身管', '需要连续、等直径箭身')
        end = positions[id(tube)]+lengths[id(tube)]
    p['body'].update(nose_shape=shape, diameter_m=diameter, length_m=end,
                     nose_length_m=number(nose, 'length'), fin_count=int(number(fin, 'fincount')),
                     fin_root_m=number(fin, 'rootchord'), fin_tip_m=number(fin, 'tipchord'),
                     fin_span_m=number(fin, 'height'), fin_sweep_m=number(fin, 'sweeplength'),
                     fin_position_m=positions[id(fin)], fin_thickness_m=number(fin, 'thickness'),
                     fin_profile=fin.findtext('crosssection', 'square'))
    if number(fin, 'cant', 0.) != 0:
        record('rejected', '尾翼安装角', 'MVP不支持自旋尾翼')
    if number(fin, 'fincount') != int(number(fin, 'fincount')) or number(fin, 'radiusoffset', 0.) != 0:
        record('rejected', '尾翼安装', '尾翼片数须为整数且紧贴箭身')
    if number(fin, 'filletradius', 0.) != 0:
        record('rejected', '尾翼圆角', 'MVP不支持非零胶接圆角')
    finishes = [c.findtext('finish', 'normal') for c in [nose, *tubes, fin]]
    if any(value not in ROUGHNESS for value in finishes):
        record('rejected', '表面处理', '未知OpenRocket粗糙度预设')
    else:
        p['body']['surface_roughness_m'] = max(ROUGHNESS[v] for v in finishes)
        record('mapped' if len(set(finishes)) == 1 else 'approximated', '表面处理',
               f"23.09粗糙度预设，统一取 {p['body']['surface_roughness_m']*1e6:g} 微米")
    record('mapped', '外形', f'{shape}头锥、等径箭身、{p["body"]["fin_count"]}片梯形尾翼')
    parents = {id(child): parent for parent in rocket.iter() for child in parent.findall('subcomponents/*')}
    for node in components:
        if node.tag == 'stage' and node.find('overridemass') is None:
            continue
        ancestor = parents.get(id(node)); covered = False
        while ancestor is not None:
            if ancestor.findtext('overridesubcomponentsmass') == 'true':
                covered = True
            ancestor = parents.get(id(ancestor))
        if covered:
            continue
        if node.find('overridemass') is None or node.find('overridecg') is None:
            record('rejected', node.findtext('name', node.tag), 'MVP需要显式覆盖质量和覆盖重心')
            continue
        include_mass = node.findtext('overridesubcomponentsmass', 'false') == 'true'
        include_cg = node.findtext('overridesubcomponentscg', 'false') == 'true'
        if include_mass != include_cg:
            record('rejected', '质量覆盖', '子组件质量与重心覆盖须同时启用')
            continue
        mass = number(node, 'overridemass')
        if mass < 0:
            record('rejected', '覆盖质量', '质量不能为负')
        if mass > 0:
            p['body']['parts'].append(dict(name=node.findtext('name', node.tag), mass_kg=mass,
                position_m=positions[id(node)]+number(node, 'overridecg'),
                length_m=lengths[id(node)], radius_m=diameter/2))
    record('approximated', '质量与惯量', '采用显式覆盖质量及重心，横向惯量按细圆筒近似')
    simulations = root.findall('simulations/simulation')
    if not simulations or not 0 <= simulation_index < len(simulations):
        record('rejected', '仿真条件', '须保存至少一个仿真配置并选择有效编号')
        return finish()
    simulation = simulations[simulation_index]
    reference = reference_data(simulation)
    if reference and reference['source_status'] != 'uptodate':
        record('discarded', '离线参考', '保存的仿真状态为'+reference['source_status']+'，请重新运行OpenRocket后保存')
        reference = None
    elif reference:
        record('mapped', '离线参考', f"保存了{len(reference['samples'])}个时间点")
        if 'groundhit' not in reference['events']:
            record('approximated', '参考终止', '未保存落地事件，飞行时间和落点距离不作比较')
    conditions = simulation.find('conditions')
    if conditions is None:
        record('rejected', '仿真条件', '缺少conditions')
        return finish(reference=reference)
    p['launch'].update(rail_length_m=number(conditions, 'launchrodlength'),
        rail_tilt_deg=number(conditions, 'launchrodangle'), rail_azimuth_deg=number(conditions, 'launchroddirection'),
        altitude_m=number(conditions, 'launchaltitude'))
    p['wind'].update(mode='constant', shear_exponent=0., speed_m_s=number(conditions, 'windaverage'),
                     direction_deg=number(conditions, 'winddirection', 0.),
                     gust_enabled=number(conditions, 'windturbulence', 0.) > 0,
                     gust_fraction=number(conditions, 'windturbulence', 0.))
    atmosphere = conditions.find('atmosphere')
    if atmosphere is not None and atmosphere.get('model') != 'isa':
        record('rejected', '大气', 'MVP需要ISA标准大气')
    if conditions.findtext('geodeticmethod', 'flat') != 'flat':
        record('approximated', '地理模型', '采用本地东北天平面坐标，不计算地球曲率和科氏力')
    record('approximated', '姿态与环境', '采用本程序B档及阻尼、ISA重力实现；未导入OpenRocket仿真扩展')
    if simulation.find('extensions/*') is not None or simulation.find('extension') is not None:
        record('rejected', '仿真扩展', 'MVP不支持OpenRocket仿真扩展')
    record('mapped', '发射条件', f'采用第{simulation_index+1}/{len(simulations)}个配置，均匀风，风廓线指数0')
    if p['wind']['gust_enabled']:
        record('approximated', '湍流', 'OU阵风σ=平均风速×湍流强度，相关时间采用项目默认值')
    if conditions.find('winddirection') is None:
        record('approximated', '风向', '23.09文件未保存风向，采用0°来向，落点比较使用距离')
    chutes = [c for c in components if c.tag == 'parachute']
    config_id = conditions.findtext('configid')
    def deployment(chute):
        return next((c for c in chute.findall('deploymentconfiguration') if c.get('configid') == config_id), chute)
    if len(chutes) == 2:
        modes = [deployment(c).findtext('deployevent') for c in chutes]
        if len(set(modes)) == 2 and 'altitude' not in modes:
            record('rejected', '双伞顺序', 'MVP不支持混用延时弹射和最高点的双伞触发')
        chutes.sort(key=lambda c: (deployment(c).findtext('deployevent') == 'altitude',
                                  -number(deployment(c), 'deployaltitude', 200.) if deployment(c).findtext('deployevent') == 'altitude'
                                  else number(deployment(c), 'deploydelay', 0.)))
    if len(chutes) > 2:
        record('rejected', '回收', '最多支持首伞与主伞')
    p['recovery']['mode'] = 'none'
    for i, chute in enumerate(chutes[:2]):
        trigger = deployment(chute)
        event = trigger.findtext('deployevent')
        modes = {'apogee': 'apogee', 'altitude': 'altitude', 'ejection': 'motor_delay'}
        if event not in modes:
            record('rejected', '开伞事件', str(event))
            continue
        group = p['recovery'] if i == 0 else p['recovery']['main']
        if event == 'altitude' and number(trigger, 'deploydelay', 0.) != 0:
            record('rejected', '高度触发延时', 'MVP高度触发仅支持零延时')
        group.update(mode=modes[event], delay_s=number(trigger, 'deploydelay', 0.),
                     deploy_altitude_m=number(trigger, 'deployaltitude', 200.),
                     area_m2=math.pi*number(chute, 'diameter')**2/4,
                     drag_coefficient=number(chute, 'cd'), inflation_time_s=0.)
        if i:
            group['enabled'] = True
        record('mapped', '首伞' if i == 0 else '主伞', '按Cd×面积换算CdA，采用源文件瞬时展开事件')
    p['recovery']['main_replace_drogue'] = False
    mounts = [(node, node.find('motormount')) for node in components if node.find('motormount') is not None]
    motor_nodes = [(node, mount, motor) for node, mount in mounts for motor in mount.findall('motor')
                   if motor.get('configid') == config_id]
    if len(motor_nodes) != 1:
        record('rejected', '发动机', '需要当前配置中的单台发动机')
        return finish(reference=reference)
    mount_node, mount, source_motor = motor_nodes[0]
    ignition = next((c for c in mount.findall('ignitionconfiguration') if c.get('configid') == config_id), mount)
    if ignition.findtext('ignitionevent') not in ('launch', 'automatic') or number(ignition, 'ignitiondelay', 0.) != 0:
        record('rejected', '点火事件', 'MVP仅支持发射时点火、零点火延时')
    request = {key: source_motor.findtext(key, '') for key in ('manufacturer', 'designation', 'digest')}
    request.update(diameter_m=number(source_motor, 'diameter'), length_m=number(source_motor, 'length'))
    if motor_record is None:
        matches = []
        files = sorted({file for directory in motor_directories for file in Path(directory).glob('*.eng')})
        if len(files) > 1000:
            raise ProjectError('发动机目录超过1000个ENG文件')
        for file in files:
            if file.stat().st_size > 2*1024*1024:
                continue
            try:
                candidates = read_eng(file)
            except ProjectError:
                record('discarded', '发动机文件', file.name+'格式无效，已跳过')
                continue
            for candidate in candidates:
                if (candidate['name'] == request['designation'] and candidate.get('manufacturer', '').casefold() == request['manufacturer'].casefold()
                        and abs(candidate['diameter_m']-request['diameter_m']) < 1e-6
                        and abs(candidate['length_m']-request['length_m']) < 1e-6):
                    matches.append(candidate)
        if len(matches) == 1:
            motor_record = matches[0]
    if motor_record is None:
        record('required', '发动机推力', '请选择匹配的ENG发动机：'+request['manufacturer']+' '+request['designation'])
        return finish(reference=reference, motor_request=request)
    if (motor_record['name'] != request['designation'] or
        motor_record.get('manufacturer', '').casefold() != request['manufacturer'].casefold() or
        abs(motor_record['diameter_m']-request['diameter_m']) > 1e-6 or
        abs(motor_record['length_m']-request['length_m']) > 1e-6):
        record('rejected', '发动机匹配', '所选ENG的厂商、型号或尺寸与ORK不同')
    p['motor'].update({k: v for k, v in motor_record.items() if k in p['motor']})
    p['motor']['mode'] = 'curve'
    motor_position = positions[id(mount_node)]+lengths[id(mount_node)]+number(mount, 'overhang', 0.)-request['length_m']/2
    p['motor'].update(position_m=motor_position, propellant_position_m=motor_position)
    delay = source_motor.findtext('delay', 'none')
    p['motor']['ejection_delay_s'] = None if delay == 'none' else float(delay)
    record('approximated', '发动机', '已载入用户ENG曲线，源digest保留在报告中，质量按总冲比例消耗；源digest='+request['digest'])
    if any(r['status'] == 'rejected' for r in items):
        return finish(reference=reference)
    try:
        validate_project(p)
    except ProjectError as error:
        record('rejected', '项目范围', str(error))
        return finish(reference=reference)
    if reference:
        first = reference['samples'][0]
        mass = MassModel(p, build_motor(p)).at(first['time_s'])
        for metric, actual in (('mass_kg', mass.mass_kg), ('cg_m', mass.cg_m)):
            expected = first.get(metric)
            if expected is not None:
                relative = abs(actual-expected)/max(abs(expected), 1e-9)
                record('mapped' if relative <= .01 else 'approximated', metric,
                       f'首点差异 {relative:.3%}'+('，超过2%需复核' if relative > .02 else ''))
    else:
        record('required', '离线对照', '源文件未保存仿真时序，可导入构型后运行本程序')
    record('discarded', '显示与外观', '颜色、贴图和视图设置')
    return finish(p, reference)


def import_ork(path, motor_directories=(), motor_record=None, simulation_index=0):
    try:
        return _import_ork(path, motor_directories, motor_record, simulation_index)
    except ProjectError:
        raise
    except (OSError, ValueError, TypeError, KeyError, OverflowError) as error:
        raise ProjectError('ORK字段或发动机记录无效：'+str(error)) from error
