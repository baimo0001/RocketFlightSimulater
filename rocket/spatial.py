"""Prescribed-attitude translation model for educational rocket recovery.

East/north/up coordinates, flat terrain, constant horizontal wind and an
isotropic CdA approximation. This does not model attitude dynamics or gusts.
The established one-dimensional solver remains in flight.py.
"""
import math

import numpy as np
from scipy.integrate import solve_ivp
from scipy.optimize import brentq

from .atmosphere import atmosphere
from .motor import G0
from .project import ProjectError


def simulate_spatial(project, motor, environment, cancel=None):
    def check_cancel():
        if cancel is not None and cancel.is_set():
            raise ProjectError('计算已取消')

    check_cancel()
    p, env = project, environment
    launch, recovery, solver = p['launch'], p['recovery'], p['solver']
    axis = np.array([math.tan(math.radians(env['tilt_east_deg'])),
                     math.tan(math.radians(env['tilt_north_deg'])), 1.])
    axis /= np.linalg.norm(axis)
    ux, uy, uz = (float(value) for value in axis)
    wind_x, wind_y = env['wind_east_m_s'], env['wind_north_m_s']
    thrust_factor, mass_factor, density_factor = (env[name] for name in
                                                 ('thrust_factor', 'mass_factor', 'density_factor'))
    dry_mass = sum(part['mass_kg'] for part in p['body']['parts']) + p['motor']['dry_mass_kg']
    body_cda = p['body']['drag_coefficient'] * math.pi * p['body']['diameter_m']**2 / 4
    canopy_cda = recovery['area_m2'] * recovery['drag_coefficient']
    limit = float(solver['max_time_s'])

    def surplus(time):
        thrust, remaining, _ = motor.at(time)
        return thrust * thrust_factor - (dry_mass + remaining) * mass_factor * G0 * uz

    lift = 0. if surplus(0.) > 0 else None
    nodes = np.unique(np.r_[motor.time, (motor.time[1:] + motor.time[:-1]) / 2])
    if lift is None:
        last = 0.
        for node in nodes[1:]:
            check_cancel()
            if surplus(float(node)) > 0:
                lift = brentq(surplus, last, float(node))
                break
            last = float(node)

    y = np.zeros(6)
    time = 0.
    peak_height = peak_mach = 0.
    rail_exited = deployed = landed = model_limit = False
    apogee_time = deployment_altitude = rail_exit_speed = None
    warnings = []
    calls = 0
    if lift is None:
        status = 'no_liftoff'
        time = min(limit, motor.duration)
    elif lift >= limit:
        status, time = 'truncated', limit
    else:
        time = float(lift)
        while time < limit - 1e-9 and not landed and not model_limit:
            check_cancel()
            deploy_time = (apogee_time + recovery['delay_s']
                           if apogee_time is not None and recovery['mode'] == 'apogee' else math.inf)
            if not deployed and recovery['mode'] == 'apogee' and time >= deploy_time - 1e-8:
                deployed = True
                deployment_altitude = max(0., float(y[2]))
            next_nodes = motor.time[motor.time > time + 1e-9]
            target = min(limit, float(next_nodes[0]) if len(next_nodes) else limit)
            if not deployed and time + 1e-9 < deploy_time < target:
                target = deploy_time
            cda = body_cda + (canopy_cda if deployed else 0.)

            def derivative(ti, state):
                nonlocal calls
                calls += 1
                if calls % 16 == 0:
                    check_cancel()
                altitude = min(20000., max(-500., launch['altitude_m'] + state[2]))
                rho = atmosphere(altitude, launch['temperature_k'],
                                 launch['sea_level_pressure_pa'])[0] * density_factor
                thrust, remaining, _ = motor.at(ti)
                mass = (dry_mass + remaining) * mass_factor
                vx, vy, vz = state[3:]
                ax_air, ay_air, az_air = vx - wind_x, vy - wind_y, vz
                relative_speed = math.sqrt(ax_air*ax_air + ay_air*ay_air + az_air*az_air)
                drag_scale = -.5 * rho * cda * relative_speed / mass
                acceleration = thrust * thrust_factor / mass
                ax = acceleration*ux + drag_scale*ax_air
                ay = acceleration*uy + drag_scale*ay_air
                az = acceleration*uz + drag_scale*az_air - G0
                if not rail_exited:
                    along_speed = vx*ux + vy*uy + vz*uz
                    along_acceleration = ax*ux + ay*uy + az*uz
                    along_distance = state[0]*ux + state[1]*uy + state[2]*uz
                    if along_distance <= 0 and along_speed <= 0 and along_acceleration <= 0:
                        return [0.] * 6
                    return [along_speed*ux, along_speed*uy, along_speed*uz,
                            along_acceleration*ux, along_acceleration*uy, along_acceleration*uz]
                return [vx, vy, vz, ax, ay, az]

            events, names = [], []
            def add(name, function, direction):
                function.terminal = True
                function.direction = direction
                events.append(function)
                names.append(name)
            add('landing', lambda ti, state: state[2] if ti > lift + 1e-7 else 1e-12, -1)
            add('model_limit', lambda ti, state: 20000 - launch['altitude_m'] - state[2], -1)
            if not rail_exited:
                add('rail_exit', lambda ti, state: float(np.dot(state[:3], axis)) - launch['rail_length_m'], 1)
            if apogee_time is None:
                add('apogee', lambda ti, state: state[5] if ti > lift + 1e-7 else 1e-12, -1)
            if (not deployed and apogee_time is not None and recovery['mode'] == 'altitude'
                    and y[2] >= recovery['deploy_altitude_m'] - 1e-8):
                add('deployment', lambda ti, state: state[2] - recovery['deploy_altitude_m'], -1)
            solution = solve_ivp(derivative, (time, target), y, dense_output=True, events=events,
                                 rtol=solver['rtol'], atol=1e-9, max_step=solver['max_step_s'])
            if not solution.success:
                raise ProjectError('落点飞行积分未收敛：' + solution.message)
            diagnostic_times = np.r_[solution.t, (solution.t[1:] + solution.t[:-1]) / 2]
            states = solution.sol(diagnostic_times)
            peak_height = max(peak_height, float(np.max(states[2])))
            for state in states.T:
                sound = atmosphere(min(20000., max(-500., launch['altitude_m'] + state[2])),
                                   launch['temperature_k'], launch['sea_level_pressure_pa'])[3]
                airspeed = math.sqrt((state[3]-wind_x)**2 + (state[4]-wind_y)**2 + state[5]**2)
                peak_mach = max(peak_mach, airspeed / sound)
            old_time = time
            time, y = float(solution.t[-1]), solution.y[:, -1]
            triggered = next((names[i] for i, values in enumerate(solution.t_events) if len(values)), None)
            if triggered == 'rail_exit':
                rail_exited = True
                rail_exit_speed = float(np.linalg.norm(y[3:]))
            elif triggered == 'apogee':
                apogee_time = time
            elif triggered == 'deployment':
                deployed = True
                deployment_altitude = max(0., float(y[2]))
            elif triggered == 'landing':
                landed = True
            elif triggered == 'model_limit':
                model_limit = True
            if time <= old_time and triggered is None:
                raise ProjectError('落点飞行积分未推进')
        status = 'landed' if landed else 'model_limit' if model_limit else 'truncated'
        if not rail_exited:
            status = 'no_rail_exit'
    if status != 'landed':
        warnings.append({'no_liftoff': '未起飞', 'no_rail_exit': '未离轨',
                         'model_limit': '超过大气模型高度上限', 'truncated': '尚未落地，已达最大仿真时间'}[status])
    if peak_mach >= .8:
        warnings.append('相对空气马赫数达到0.8，超出亚声速近似适用范围')
    if status == 'landed' and deployment_altitude is None and recovery['mode'] != 'none':
        warnings.append('落地前未开伞')
    return {'status': status, 'valid_subsonic': bool(peak_mach < .8 and not model_limit),
            'east_m': float(y[0]) if status == 'landed' else None,
            'north_m': float(y[1]) if status == 'landed' else None,
            'apogee_m': peak_height, 'deployment_altitude_m': deployment_altitude,
            'flight_time_s': time, 'max_mach': peak_mach,
            'rail_exit_speed_m_s': rail_exit_speed, 'warnings': warnings}
