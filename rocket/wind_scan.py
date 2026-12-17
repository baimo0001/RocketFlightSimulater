"""Deterministic wind sweeps through the same flight kernel and field rules."""
import copy
import csv
import json
import math
import multiprocessing
import os
from concurrent.futures import ProcessPoolExecutor, wait, FIRST_COMPLETED
from pathlib import Path
from .project import ProjectError, validate_project, without_source_fields
from .motor import build_motor
from .cancellable import integrate_flight

_WORKER_PROJECT = None
_WORKER_MOTOR = None
_WORKER_CANCEL = None


def _initialize(project, cancel):
    global _WORKER_PROJECT, _WORKER_MOTOR, _WORKER_CANCEL
    _WORKER_PROJECT = project
    _WORKER_MOTOR = build_motor(project)
    _WORKER_CANCEL = cancel


def _flight(project, motor, speed, cancel=None):
    case = copy.deepcopy(project)
    case['wind'].update(speed_m_s=float(speed), gust_enabled=False)
    from .model_sensitivity import annotate
    flight = integrate_flight(case, motor, {'skip_risk':True}, cancel=cancel, retain_samples=False)
    annotate(flight,reason='disabled')
    return dict(wind_m_s=float(speed), distance_m=math.hypot(flight['east_m'], flight['north_m'])
                if flight['east_m'] is not None else None,
                status=flight['status'], passed=bool(flight['assessment']['overall_pass'] and flight['status']=='landed'),
                assessment=flight['assessment'], **flight['summary'])


def _worker(speed):
    return _flight(_WORKER_PROJECT, _WORKER_MOTOR, speed, _WORKER_CANCEL)


def monotonicity(rows):
    checks = {}
    for key in ('apogee_m', 'distance_m', 'max_alpha_deg'):
        values = [row[key] for row in rows if row.get(key) is not None]
        delta = [b-a for a, b in zip(values, values[1:])]
        tolerance = max(1e-7, max(map(abs, values), default=0.)*1e-7)
        checks[key] = dict(increasing=all(d >= -tolerance for d in delta),
                           decreasing=all(d <= tolerance for d in delta))
    passed = [row['passed'] for row in rows]
    checks['pass_sequence'] = not any(not a and b for a, b in zip(passed, passed[1:]))
    return checks


def scan_wind(project, upper_m_s=12., step_m_s=1., tolerance_m_s=.05, workers=0, cancel=None, progress=None):
    validate_project(project)
    for value in (upper_m_s, step_m_s, tolerance_m_s):
        if isinstance(value, bool) or not isinstance(value, (float,int)) or not math.isfinite(value) or value <= 0:
            raise ProjectError('风速上限、步长和细化精度须为有限正数')
    if upper_m_s > 100 or math.ceil(upper_m_s/step_m_s) > 1000 or tolerance_m_s > step_m_s:
        raise ProjectError('风速上限须≤100 m/s，粗扫≤1000段，细化精度不能大于步长')
    if isinstance(workers,bool) or not isinstance(workers,int) or not 0 <= workers <= 32:
        raise ProjectError('并行进程数须为0～32的整数')
    p = copy.deepcopy(without_source_fields(project))
    if p['wind']['mode'] == 'table':
        raise ProjectError('风速扫描需选择定常风或幂律风，风表请先转换为参考风速模型')
    p['wind']['gust_enabled'] = False
    # The empirical rule envelope was measured with B. A cannot expose dynamic AoA.
    requested_mode = p['attitude']['mode']
    p['attitude']['mode'] = 'B'
    speeds = [min(i*step_m_s, upper_m_s) for i in range(math.ceil(upper_m_s/step_m_s)+1)]
    worker_count = min(len(speeds), workers or min(4, os.cpu_count() or 1))
    rows = []
    def receive(row):
        if cancel is not None and cancel.is_set():
            raise ProjectError('风速扫描已取消')
        rows.append(row)
        if progress:
            progress(len(rows),len(speeds))
    if worker_count == 1:
        motor = build_motor(p)
        for speed in speeds:
            receive(_flight(p, motor, speed, cancel))
    else:
        context = multiprocessing.get_context('spawn')
        stop = context.Event()
        pool = ProcessPoolExecutor(max_workers=worker_count, mp_context=context,
                                   initializer=_initialize, initargs=(p, stop))
        pending, buffered, next_index = {}, {}, 0
        try:
            while next_index < len(speeds) or pending:
                if cancel is not None and cancel.is_set():
                    raise ProjectError('风速扫描已取消')
                while next_index < len(speeds) and len(pending)+len(buffered) < worker_count*2:
                    pending[pool.submit(_worker, speeds[next_index])] = next_index
                    next_index += 1
                done, _ = wait(pending, timeout=.05, return_when=FIRST_COMPLETED)
                for future in done:
                    buffered[pending.pop(future)] = future.result()
                while len(rows) in buffered:
                    receive(buffered.pop(len(rows)))
        finally:
            stop.set()
            for future in pending:
                future.cancel()
            pool.shutdown(wait=True, cancel_futures=True)
    # Scan all coarse nodes before refining the first pass->fail interval.
    # Later recoveries are retained and explicitly reported as nonmonotonic.
    first = next((i for i, row in enumerate(rows) if not row['passed']), None)
    refined = []
    bracket = None
    if first == 0:
        recommendation = None
        reason = '零风条件已不通过，请先复核场地规则和项目参数'
    elif first is None:
        recommendation = upper_m_s
        reason = '扫描范围内均通过，建议值仅覆盖本次扫描上限'
    else:
        low, high = rows[first-1]['wind_m_s'], rows[first]['wind_m_s']
        motor = build_motor(p)
        while high-low > tolerance_m_s:
            if cancel is not None and cancel.is_set():
                raise ProjectError('风速扫描已取消')
            row = _flight(p, motor, (low+high)/2, cancel)
            refined.append(row)
            if row['passed']:
                low = row['wind_m_s']
            else:
                high = row['wind_m_s']
        bracket = [low, high]
        recommendation = low
        reason = '首个不通过区间的二分细化，通过侧作为建议上限'
    checks = monotonicity(rows)
    if not checks['pass_sequence']:
        reason += '；存在不通过后再次通过的区间，建议上限取最早边界'
    return dict(project=p, rows=rows, refinements=refined, recommended_max_wind_m_s=recommendation,
                first_failure_bracket_m_s=bracket, reason=reason, monotonicity=checks,
                settings=dict(upper_m_s=upper_m_s,step_m_s=step_m_s,tolerance_m_s=tolerance_m_s,
                              workers=worker_count,gust_enabled=False,attitude_mode=p['attitude']['mode'],requested_attitude_mode=requested_mode))


def make_scan_figure(result):
    from .report import _figure_class
    fig = _figure_class()(figsize=(9,8), layout='constrained')
    for ax, key, label in zip(fig.subplots(3,1), ('apogee_m','distance_m','max_alpha_deg'), ('最高高度 / m','落点距离 / m','最大攻角 / °')):
        ax.plot([r['wind_m_s'] for r in result['rows']], [r[key] for r in result['rows']], 'o-')
        ax.set(xlabel='参考风速 / m/s', ylabel=label);ax.grid(alpha=.25)
        if result['recommended_max_wind_m_s'] is not None:
            ax.axvline(result['recommended_max_wind_m_s'], color='#b27626', linestyle='--')
    return fig


def scan_lines(result):
    from .launch_rules import display_notice
    lines=[result['reason'],display_notice(result['project']['site_rules']['notice']),
           f"姿态档位 {result['settings']['attitude_mode']}，阵风关闭"]
    for key,label in [('apogee_m','最高点'),('distance_m','落点距离'),('max_alpha_deg','最大攻角')]:
        check=result['monotonicity'][key]
        lines.append(label+'：'+('单调不减' if check['increasing'] else '单调不增' if check['decreasing'] else '非单调'))
    lines.append('通过序列：'+('未发现恢复通过区间' if result['monotonicity']['pass_sequence'] else '存在不通过后再次通过'))
    failed=next((r for r in result['rows'] if not r['passed']),None)
    if failed:
        lines.append(f"首个粗扫不通过风速：{failed['wind_m_s']:.4g} m/s")
        from .launch_rules import rule_lines
        lines+=rule_lines(failed['assessment'])[2:]
    lines.append('有限步长扫描不能排除采样点之间的窄区间反转；建议值只对应本次构型、场地档案和风廓线。')
    return lines


def export_scan(result, directory):
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    directory = Path(directory); directory.mkdir(parents=True, exist_ok=True)
    (directory/'wind-scan.json').write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')
    columns = ['wind_m_s','passed','apogee_m','distance_m','max_alpha_deg','max_alpha_all_deg','max_mach','rail_exit_speed_m_s']
    with (directory/'wind-scan.csv').open('w', newline='', encoding='utf-8-sig') as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, extrasaction='ignore');writer.writeheader();writer.writerows(result['rows'])
    fig=make_scan_figure(result);FigureCanvasAgg(fig);fig.savefig(directory/'wind-scan.png', dpi=150);fig.clear()
    import html
    limit=result['recommended_max_wind_m_s']
    text='无可用上限' if limit is None else f'{limit:.3f} m/s'
    (directory/'report.html').write_text('<!doctype html><meta charset="utf-8"><title>风速扫描</title>'
        '<h1>建议风速上限 '+text+'</h1><pre>'+html.escape('\n'.join(scan_lines(result)))+
        '</pre><img width="900" src="wind-scan.png"><p><a href="wind-scan.csv">逐风速数据</a> · <a href="wind-scan.json">规则、诊断及单调性检查</a></p>',encoding='utf-8')
    return directory
