"""Offline comparison of imported OpenRocket saved flight data."""
import csv
import html
import json
import math
from pathlib import Path
import numpy as np
from .pipeline import run_project
from .project import ProjectError
from .ork_import import compatibility_text

LABELS = dict(apogee_m='最高点 / m', apogee_time_s='到顶时间 / s', max_speed_m_s='最大速度 / m/s',
              rail_exit_speed_m_s='离轨速度 / m/s', flight_time_s='飞行时间 / s', distance_m='落点距离 / m')


def compare_project(project, cancel=None):
    imported = project.get('ork_import', {})
    reference = imported.get('reference')
    if not reference:
        raise ProjectError('项目没有可用于离线对照的ORK仿真时序，请在OpenRocket中保存仿真数据')
    result = run_project(project, cancel)
    flight = result['flight']
    current = dict(flight['summary'])
    current['distance_m'] = math.hypot(flight['east_m'], flight['north_m']) if flight['east_m'] is not None else None
    metrics = []
    for key, label in LABELS.items():
        actual, expected = current.get(key), reference['summary'].get(key)
        difference = actual-expected if actual is not None and expected is not None else None
        relative = difference/max(abs(expected), 1. if key=='distance_m' else 1e-9) if difference is not None else None
        metrics.append(dict(metric=key, label=label, app=actual, openrocket=expected,
                            difference=difference, relative_difference=relative))
    samples = reference['samples']
    own = flight['samples']
    times = np.array([row['time_s'] for row in samples])
    measured = np.array([row['altitude_m'] for row in samples])
    start, end = max(times[0], own[0]['time_s']), min(times[-1], own[-1]['time_s'])
    if end <= start:
        raise ProjectError('两条高度曲线没有共同时间范围')
    # Uniform time weighting avoids bias from OpenRocket's variable time steps.
    grid = np.linspace(start, end, max(2, min(10001, math.ceil((end-start)/.02)+1)))
    predicted = np.interp(grid, [r['time_s'] for r in own], [r['altitude_m'] for r in own])
    observed = np.interp(grid, times, measured)
    return dict(flight_result=result, reference=reference, metrics=metrics,
                altitude_rmse_m=float(np.sqrt(np.mean((predicted-observed)**2))),
                overlap_s=[float(start),float(end)], source_name=imported.get('source_name',''),
                source_sha256=imported.get('source_sha256',''), compatibility=imported.get('report',{}),
                overlay=[dict(time_s=float(t),app_altitude_m=float(a),openrocket_altitude_m=float(b))
                         for t,a,b in zip(grid,predicted,observed)])


def export_comparison(result, directory):
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    directory = Path(directory);directory.mkdir(parents=True,exist_ok=True)
    (directory/'comparison.json').write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
    for name, rows in [('metrics',result['metrics']),('overlay',result['overlay'])]:
        with (directory/(name+'.csv')).open('w',newline='',encoding='utf-8-sig') as stream:
            writer=csv.DictWriter(stream,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
    fig=make_comparison_figure(result);FigureCanvasAgg(fig)
    fig.savefig(directory/'comparison.png',dpi=150);fig.clear()
    def fmt(value):return '未取得' if value is None else f'{value:.5g}'
    table=''.join('<tr><td>'+html.escape(row['label'])+'</td>'+''.join('<td>'+fmt(row[k])+'</td>' for k in ('app','openrocket','difference','relative_difference'))+'</tr>' for row in result['metrics'])
    report='<!doctype html><meta charset="utf-8"><title>ORK离线对照</title><h1>'+html.escape(result['source_name'])+'</h1>'
    report+=f"<p>高度曲线RMSE {result['altitude_rmse_m']:.5g} m，共同时间区间 {result['overlap_s']} s</p>"
    report+='<table border="1" cellpadding="8"><tr><th>指标</th><th>本程序</th><th>ORK</th><th>差值</th><th>相对差值</th></tr>'+table+'</table><img width="900" src="comparison.png">'
    report+='<h2>兼容性报告</h2><pre>'+html.escape(compatibility_text(result['compatibility']))+'</pre>'
    (directory/'report.html').write_text(report,encoding='utf-8')
    return directory


def make_comparison_figure(result):
    from .report import _figure_class
    fig=_figure_class()(figsize=(9,6),layout='constrained')
    upper,lower=fig.subplots(2,1,sharex=True)
    rows=result['overlay'];t=[r['time_s'] for r in rows]
    upper.plot(t,[r['app_altitude_m'] for r in rows],label='本程序')
    upper.plot(t,[r['openrocket_altitude_m'] for r in rows],label='ORK保存数据',linestyle='--')
    upper.set(ylabel='高度 / m');upper.legend();upper.grid(alpha=.25)
    lower.plot(t,[r['app_altitude_m']-r['openrocket_altitude_m'] for r in rows])
    lower.set(xlabel='点火后时间 / s',ylabel='高度差 / m');lower.grid(alpha=.25)
    return fig
