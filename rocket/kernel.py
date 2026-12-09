"""Shared prescribed-attitude translation kernel (ENU), including all events.

Ordinary flight is the no-wind vertical specialization. Dispersion uses this
same integrator and models; compact output skips plotting samples, not physics.
"""
import math
import numpy as np
from scipy.integrate import solve_ivp
from scipy.optimize import brentq, minimize_scalar
from .aerodynamics import dynamic_viscosity
from .models import build_models
from .motor import G0
from .project import ProjectError


def integrate_flight(project, motor, environment=None, cancel=None, models=None,
                     retain_samples=True, ascent_only=False):
    p, env = project, environment or {}
    launch, q = p['launch'], p['solver']
    models = models or build_models(p, env)
    recovery, aero = models.recovery, models.aerodynamics
    axis = np.array([math.tan(math.radians(env.get('tilt_east_deg', 0.))),
                     math.tan(math.radians(env.get('tilt_north_deg', 0.))), 1.])
    axis /= np.linalg.norm(axis)
    ux, uy, uz = map(float, axis)
    tf, mf = env.get('thrust_factor', 1.), env.get('mass_factor', 1.)
    dry_mass = sum(part['mass_kg'] for part in p['body']['parts'])+p['motor']['dry_mass_kg']
    area = math.pi*p['body']['diameter_m']**2/4
    scale = p['body'].get('drag_scale', 1.)
    end = q['max_time_s']
    def check_cancel():
        if cancel is not None and cancel.is_set():
            raise ProjectError('计算已取消')
    check_cancel()
    def air_at(height):
        return models.atmosphere.at(min(20000., max(-500., launch['altitude_m']+height)))
    def airflow(ti, state):
        air = air_at(float(state[2]))
        wind = models.wind.velocity(ti, state[:3])
        relative = (float(state[3])-wind[0], float(state[4])-wind[1], float(state[5])-wind[2])
        speed = math.sqrt(sum(v*v for v in relative))
        return air, relative, speed
    def drag_at(ti, state, powered):
        air, relative, speed = airflow(ti, state)
        reynolds = air.density*speed*p['body']['length_m']/dynamic_viscosity(air.temperature)
        return air, relative, speed, aero.coefficients(speed/air.sound_speed, reynolds, powered), reynolds
    def surplus(ti):
        thrust, remaining, _ = motor.at(ti)
        return thrust*tf-(dry_mass+remaining)*mf*G0*uz
    lift = 0. if surplus(0) > 0 else None
    nodes = np.unique(np.r_[motor.time, (motor.time[1:]+motor.time[:-1])/2])
    if lift is None:
        last = 0.
        for node in nodes[1:]:
            check_cancel()
            if surplus(float(node)) > 0:
                lift = brentq(surplus, last, float(node))
                break
            last = float(node)
    state, events, segments = np.zeros(6), [], []
    burnout_state = None
    def event(name, ti, value):
        events.append({'event': name, 'time_s': float(ti), 'altitude_m': max(0., float(value[2])),
                       'velocity_m_s': float(value[5])})
    event('ignition', 0., state)
    t = peak_height = peak_speed = peak_mach = 0.
    rail_exited = landed = out_of_range = False
    apogee = deployed_at = None
    warnings = []
    calls = 0
    if lift is None:
        status, t = 'no_liftoff', min(end, motor.duration)
        warnings.append('推力未克服重量，未起飞、未离轨。')
    elif lift >= end:
        status, t = 'truncated', end
    else:
        t = float(lift)
        event('liftoff', t, state)
        while t < end-1e-9 and not landed and not out_of_range:
            check_cancel()
            deploy_time = recovery.scheduled_time(apogee)
            if deployed_at is None and t >= deploy_time-1e-8:
                deployed_at = t
                event('deployment', t, state)
            knots = motor.time[motor.time > t+1e-9]
            target = min(end, float(knots[0]) if len(knots) else end)
            if deployed_at is None and t+1e-9 < deploy_time < target:
                target = deploy_time
            def derivative(ti, yi):
                nonlocal calls
                calls += 1
                if calls % 16 == 0:
                    check_cancel()
                thrust, remaining, _ = motor.at(ti)
                air, relative, speed, estimate, _ = drag_at(ti, yi, thrust > 0)
                cda = scale*estimate.total*area + recovery.cd_area(ti-deployed_at if deployed_at is not None else -1.)
                mass = (dry_mass+remaining)*mf
                ds = -.5*air.density*cda*speed/mass
                a = thrust*tf/mass
                ax, ay, az = a*ux+ds*relative[0], a*uy+ds*relative[1], a*uz+ds*relative[2]-G0
                vx, vy, vz = yi[3:]
                if not rail_exited:
                    distance = yi[0]*ux+yi[1]*uy+yi[2]*uz
                    velocity = vx*ux+vy*uy+vz*uz
                    along = ax*ux+ay*uy+az*uz
                    if distance <= 0 and velocity <= 0 and along <= 0:
                        return [0.]*6
                    return [velocity*ux, velocity*uy, velocity*uz, along*ux, along*uy, along*uz]
                return [vx, vy, vz, ax, ay, az]
            functions, names = [], []
            def add(name, fn, direction):
                fn.terminal = True
                fn.direction = direction
                functions.append(fn)
                names.append(name)
            add('landing', lambda ti, yi: yi[2] if ti > lift+1e-7 else 1e-12, -1)
            add('model_limit', lambda ti, yi: 20000-launch['altitude_m']-yi[2], -1)
            if not rail_exited:
                add('rail_exit', lambda ti, yi: float(np.dot(yi[:3], axis))-launch['rail_length_m'], 1)
            if apogee is None:
                add('apogee', lambda ti, yi: yi[5] if ti > lift+1e-7 else 1e-12, -1)
            height_trigger = recovery.altitude_trigger(apogee)
            if deployed_at is None and height_trigger is not None and state[2] >= height_trigger-1e-8:
                add('deployment', lambda ti, yi: yi[2]-height_trigger, -1)
            sol = solve_ivp(derivative, (t, target), state, dense_output=True, events=functions,
                            max_step=q['max_step_s'], rtol=q['rtol'], atol=1e-9)
            if not sol.success:
                raise ProjectError('飞行积分未收敛：'+sol.message)
            times = np.unique(np.r_[sol.t, (sol.t[:-1]+sol.t[1:])/2])
            values = sol.sol(times)
            peak_height = max(peak_height, float(np.max(values[2])))
            speeds = np.linalg.norm(values[3:], axis=0)
            machs = np.array([airflow(ti, value)[2]/air_at(float(value[2])).sound_speed
                              for ti, value in zip(times, values.T)])
            for metric_values, kind in ((speeds, 'speed'), (machs, 'mach')):
                best = float(np.max(metric_values))
                index = int(np.argmax(metric_values))
                if retain_samples and 0 < index < len(times)-1:
                    def metric(ti):
                        value = sol.sol(ti)
                        if kind == 'speed':
                            return float(np.linalg.norm(value[3:]))
                        air, _, speed = airflow(ti, value)
                        return speed/air.sound_speed
                    opt = minimize_scalar(lambda ti: -metric(ti), bounds=(times[index-1], times[index+1]),
                                          method='bounded', options={'xatol': 1e-10})
                    best = max(best, -float(opt.fun))
                if kind == 'speed':
                    peak_speed = max(peak_speed, best)
                else:
                    peak_mach = max(peak_mach, best)
            if t <= motor.burnout_time <= float(sol.t[-1]):
                burnout_state = sol.sol(motor.burnout_time)
            if retain_samples:
                segments.append((t, float(sol.t[-1]), sol.sol))
            previous = t
            t, state = float(sol.t[-1]), sol.y[:, -1]
            triggered = next((names[i] for i, ts in enumerate(sol.t_events) if len(ts)), None)
            if triggered:
                event(triggered, t, state)
                if triggered == 'rail_exit':
                    rail_exited = True
                elif triggered == 'apogee':
                    apogee = t
                    if ascent_only:
                        break
                elif triggered == 'deployment':
                    deployed_at = t
                elif triggered == 'landing':
                    landed = True
                elif triggered == 'model_limit':
                    out_of_range = True
            if t <= previous and triggered is None:
                raise ProjectError('飞行积分未推进')
        status = 'apogee' if ascent_only and apogee is not None else 'landed' if landed else 'model_limit' if out_of_range else 'truncated'
        if not rail_exited:
            status = 'no_rail_exit'
            warnings.append('未离轨；该次轨迹不能作为正常自由飞行结果。')
        if status == 'truncated':
            warnings.append('达到最大仿真时间，轨迹截断；尚未发生的事件不予推算。')
        if out_of_range:
            warnings.append('超过大气模型 20000 m 上限，停止积分。')
    if t >= motor.burnout_time:
        value = burnout_state if burnout_state is not None else np.zeros(6)
        event('burnout', motor.burnout_time, value)
    events.sort(key=lambda row: row['time_s'])
    samples = []
    if retain_samples:
        sample_times = np.unique(np.r_[np.arange(0, t, q['output_step_s']), t, [e['time_s'] for e in events]])
        index = 0
        for ti in sample_times:
            while index+1 < len(segments) and segments[index][1] < ti-1e-9:
                index += 1
            seg = segments[index] if segments else None
            value = seg[2](ti) if seg and seg[0]-1e-9 <= ti <= seg[1]+1e-9 else np.zeros(6)
            height = max(0., float(value[2]))
            if landed and abs(ti-t) < 1e-8:
                height = 0.
            thrust, remaining, pressure = motor.at(float(ti))
            mass = (dry_mass+remaining)*mf
            m = p['motor']
            cg = (sum(part['mass_kg']*part['position_m'] for part in p['body']['parts'])
                  + m['dry_mass_kg']*m['position_m']+remaining*m['propellant_position_m'])/(dry_mass+remaining)
            air, relative, speed, estimate, reynolds = drag_at(float(ti), value, thrust > 0)
            cda = scale*estimate.total*area + recovery.cd_area(ti-deployed_at if deployed_at is not None else -1.)
            drag = -.5*air.density*cda*speed*relative[2]
            acceleration = (thrust*tf*uz+drag)/mass-G0 if lift is not None and ti >= lift else 0.
            samples.append({'time_s': float(ti), 'altitude_m': height, 'velocity_m_s': float(value[5]),
                            'acceleration_m_s2': acceleration, 'mass_kg': mass, 'cg_m': cg,
                            'thrust_n': thrust*tf, 'drag_n': drag, 'dynamic_pressure_pa': .5*air.density*speed*speed,
                            'mach': speed/air.sound_speed, 'density_kg_m3': air.density, 'pressure_pa': pressure,
                            'remaining_propellant_kg': remaining, 'cd_model': estimate.total, 'cd_body': scale*estimate.total,
                            'cd_friction': scale*estimate.friction, 'cd_nose_pressure': scale*estimate.nose_pressure,
                            'cd_fin_pressure': scale*estimate.fin_pressure, 'cd_base': scale*estimate.base, 'reynolds': reynolds})
            samples[-1].update({'cd_'+key:scale*getattr(estimate,key,0.) for key in
                               ('body_friction','fin_friction','nose_wave','fin_leading','fin_trailing',
                                'fin_interference','launch_lug')})
    if peak_mach >= .8:
        warnings.append('相对空气马赫数达到0.8，超出亚声速静稳定和预设姿态近似的验证范围。')
    if peak_mach > 2 and getattr(aero, 'mode', 'constant') == 'geometry':
        warnings.append('马赫数超过2，几何阻力关联式外推，未验证该速度范围。')
    if recovery.mode != 'none' and deployed_at is None and status == 'landed':
        warnings.append('落地前未满足开伞条件。')
    summary = {'apogee_m': peak_height, 'max_speed_m_s': peak_speed, 'max_mach': peak_mach, 'flight_time_s': t,
               'landing_speed_m_s': abs(float(state[5])) if landed else None,
               'rail_exit_speed_m_s': next((e['velocity_m_s'] for e in events if e['event'] == 'rail_exit'), None),
               'deployment_altitude_m': next((e['altitude_m'] for e in events if e['event'] == 'deployment'), None)}
    return {'status': status, 'valid_subsonic': bool(peak_mach < .8 and not out_of_range),
            'drag_model': getattr(aero, 'mode', 'custom'), 'summary': summary, 'samples': samples,
            'events': events, 'warnings': warnings,
            'east_m': float(state[0]) if landed else None, 'north_m': float(state[1]) if landed else None}
