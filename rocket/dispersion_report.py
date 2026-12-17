"""Plot and export Monte Carlo results without a GUI or mandatory network access."""

import csv
import hashlib
import html
import json
from math import asin, atan2, cos, degrees, hypot, log10, radians, sin, tau
from pathlib import Path
from .error_warnings import EXPERIMENTAL_NOTICE
from . import APP_NAME
import re
from xml.etree import ElementTree

import numpy as np

from .dispersion_stats import valid_landings, numerical_landings, summarize_trials
from .report import _figure_class
from .notice_rates import CHANNELS, table_rows, csv_rows, from_landings


PLOT_TITLES = {
    "dispersion_scatter": "落点散布",
    "dispersion_deployment": "开伞高度分布",
    "dispersion_sensitivity": "输入参数与落点的秩相关",
}
MODEL_NOTE = (
    "采用共享的 ENU 三维平动与箭轴姿态内核，包含风廓线、OU 阵风与渐进双伞回收。"
    "不含地形、滚转、科氏力或多级。"
)
STATISTICS_NOTE = (
    "有效统计仅包含已落地且未触发本次场地档案有效性规则的样本；同时检查正静裕度和大气范围。"
    "发射条件筛查提示另行计数；数值落地不等于模型有效。"
    "有效样本椭圆是筛选后的条件统计，排除越界点可能缩小范围；同时报告全部数值落点的范围和椭圆。"
    "默认椭圆使用拆分保形法估计 95% 预测区域。固定样本数且样本可交换时有边际覆盖保证，自动停止时不作保证。样本不足或退化时仅描述本次样本。不能用作实际安全边界。失败、未落地或未完成试验没有可统计的落点。"
    "风险区为用户指定的圆，分别以有效落点数和全部数值落点数为分母，不代表对水域、道路或人群的识别。"
    "Spearman 秩相关量化关联程度，无法据此确定因果关系或方差贡献。"
)
_GEOGRAPHIC_NOTE = (
    "以发射点为起点，用 atan2(东偏移, 北偏移) 作为方位角、水平距离除以球半径 "
    "6,371,008.8 m 作为圆心角，计算球面正算经纬度。"
    "坐标以经度、纬度顺序记录，供局部地理参考。"
)
_STYLES = """
body{font:16px/1.6 system-ui,sans-serif;color:#193348;max-width:1000px;margin:32px auto;padding:0 20px}
h1{line-height:1.2}h2{margin-top:30px}img{width:100%;height:auto}
table{border-collapse:collapse;width:100%}td,th{padding:6px 10px;border-bottom:1px solid #ccd8df;text-align:left}
pre{overflow:auto;background:#f3f7f8;padding:16px}a{color:#087f8c}
.selection{border:2px solid #a66100;background:#fff6e5;padding:16px;font-size:18px;font-weight:600}
@media print{img{break-inside:avoid}}
"""
_INPUT_COLUMNS = (
    "wind_speed_m_s", "wind_direction_deg", "wind_east_m_s", "wind_north_m_s",
    "thrust_factor", "mass_factor", "density_factor", "tilt_east_deg", "tilt_north_deg",
    'wind_shear_exponent','gust_sigma_m_s','gust_seed','aero_damping','temperature_offset_k','cg_shift_m',
    'cd_factor','deployment_delay_offset_s','parachute_factor','thrust_tilt_east_deg','thrust_tilt_north_deg',
)
_TRIAL_COLUMNS = (
    "index", "valid", "status", "east_m", "north_m", "apogee_m",
    "deployment_altitude_m", "flight_time_s", "max_mach", "error",
    'rail_exit_speed_m_s','landing_speed_m_s','landing_energy_j','opening_load_estimate_n',
    'main_deployment_altitude_m','max_alpha_deg','max_alpha_time_s','max_alpha_dynamic_pressure_pa','max_rotation_step_period_fraction',
    'rail_exit_alpha_deg','rail_exit_wind_speed_m_s','rail_exit_wind_speed_ratio','minimum_static_margin_cal',
    'rail_exit_static_margin_cal','max_alpha_all_deg','max_dynamic_pressure_pa',
    'launch_thrust_weight_ratio','liftoff_thrust_weight_ratio',
    'deployment_speed_m_s','deployment_airspeed_m_s','deployment_flight_path_angle_deg',
    'main_deployment_speed_m_s','main_deployment_airspeed_m_s','main_deployment_flight_path_angle_deg',
    'deployment_apogee_offset_s',
    'alpha_over_5_duration_s','lateral_impulse_proxy_pa_s',
    'alpha_over_10_duration_s','alpha_over_20_duration_s','negative_margin_exposure_cal_pa_s',
    'free_minimum_static_margin_cal','max_q_static_margin_cal','burnout_static_margin_cal',
    'error_risk','calibration_state','model_sensitivity','profile_height_pct','profile_distance_m',
    'profile_limit_m','damping_height_pct','damping_distance_m','damping_limit_m',
    'alpha_over_5_all_duration_s','lateral_impulse_proxy_all_pa_s',
    'model_flags','launch_flags','scope_flags','error_flags',
)
_COLOR = "#087f8c"
_ACCENT = "#b27626"
_EARTH_RADIUS_M = 6_371_008.8
_FORMULA_PREFIX = re.compile(r"^[\s\ufeff]*[=+\-@＝＋－＠]")
_XML_INVALID = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def _scatter(ax, result, landed):
    from matplotlib.patches import Circle, Ellipse

    summary = _with_population(result)
    extent = max((abs(zone[key]) for zone in summary["risks"]
                  for key in ("east_m", "north_m", "radius_m")), default=0.0)
    # Keep extremely large but finite dimensions representable in Matplotlib.
    axis_unit = 10.0 ** int(log10(extent)) if extent > 1e100 else 1.0
    unit_label = "m" if axis_unit == 1.0 else f"{axis_unit:.0e} m"
    if landed:
        for state,color,label in [('low',_COLOR,'低敏感度'),('high','#c1660a','高敏感度'),('unassessed','#6e7685','未评估')]:
            subset=[r for r in landed if (r.get('assessment') or {}).get('error_risk','unassessed')==state]
            if subset:
                ax.scatter([row["east_m"]/axis_unit for row in subset],[row["north_m"]/axis_unit for row in subset],
                           s=15,alpha=.68,color=color,label=f'{label}（{len(subset)}）')
        extrapolated=[r for r in landed if (r.get('assessment') or {}).get('calibration_state')=='outside']
        if extrapolated:
            ax.scatter([r['east_m']/axis_unit for r in extrapolated],[r['north_m']/axis_unit for r in extrapolated],
                       s=34,facecolors='none',edgecolors='#7d4292',label='超出标定范围')
    else:
        _empty(ax, "没有有效落点")
    diagnostic=[r for r in numerical_landings(result['trials']) if not r['valid']]
    if diagnostic:
        ax.scatter([r['east_m']/axis_unit for r in diagnostic],[r['north_m']/axis_unit for r in diagnostic],
                   marker='x',s=22,color='#b53333',label=f'模型越界诊断落点（{len(diagnostic)}）')
    ax.scatter(0, 0, marker="^", s=55, zorder=4, color="#243c51", label="发射点")
    for ellipse, color, style, name in (
            (summary['all_landings']['ellipse'], '#b53333', '--', '全部数值落点'),
            (summary['low_risk']['ellipse'], _COLOR, '-', '低敏感度子集')):
        if not ellipse:
            continue
        east, north, major, minor = (ellipse[key] / axis_unit for key in
                                     ("center_east_m", "center_north_m", "semi_major_m", "semi_minor_m"))
        label = f"{name} {'95% 预测估计' if ellipse.get('predictive') else '描述椭圆'}（样本内 {ellipse['coverage']:.1%}）"
        if ellipse["rank"] == 2:
            ax.add_patch(Ellipse((east, north), 2 * major, 2 * minor, angle=ellipse["angle_deg"],
                                 facecolor="none", edgecolor=color, linestyle=style, linewidth=1.6, label=label))
        elif ellipse["rank"] == 1:
            angle = radians(ellipse["angle_deg"])
            dx, dy = major * cos(angle), major * sin(angle)
            ax.plot([east - dx, east + dx], [north - dy, north + dy], color=color, linestyle=style, label=label)
        else:
            ax.scatter(east, north, s=110, facecolors="none", edgecolors=color, label=label)
    bounds=summary['all_landings']['bounds']
    if bounds:
        ax.plot([bounds[k]/axis_unit for k in ('east_min_m','east_max_m','east_max_m','east_min_m','east_min_m')],
                [bounds[k]/axis_unit for k in ('north_min_m','north_min_m','north_max_m','north_max_m','north_min_m')],
                color='#636b76',linestyle=':',label='全部数值落点范围（100%）')
    selection=summary['selection']
    ax.set_title('落点散布\n有效比例 '+_display(selection['valid_fraction_completed'],'.1%')+
                 f"（{len(landed)}/{summary['counts']['completed']} 次已完成）")
    for zone in summary["risks"]:
        center = (zone["east_m"] / axis_unit, zone["north_m"] / axis_unit)
        ax.add_patch(Circle(center, zone["radius_m"] / axis_unit, facecolor="#c65252",
                            alpha=0.35, edgecolor="#a22b2b", label=zone["name"]))
    ax.set(xlabel=f"东向距离 / {unit_label}", ylabel=f"北向距离 / {unit_label}", aspect="equal")
    ax.autoscale_view()
    for label in ax.legend(loc="upper left", bbox_to_anchor=(1.02, 1), fontsize=8).get_texts():
        label.set_parse_math(False)
    ax.grid(alpha=0.25)


def _empty(ax, message):
    ax.text(0.5, 0.55, message, ha="center", va="center", transform=ax.transAxes)


def _deployment(ax, result, landed):
    ax.set(xlabel="开伞高度 / m", ylabel="样本数")
    values = [row["deployment_altitude_m"] for row in landed if row["deployment_altitude_m"] is not None]
    if not values:
        _empty(ax, "有效落点中没有开伞记录")
        return
    ax.hist(values, bins=min(30, int(np.ceil(np.sqrt(len(values))))), color=_COLOR, edgecolor="white")
    median = result["summary"]["deployment"]["p50_m"]
    ax.axvline(median, color=_ACCENT, linestyle="--", label=f"中位数 {median:.4g} m · 已开伞 {len(values)}")
    ax.legend()
    ax.grid(axis="y", alpha=0.25)


def _sensitivity(ax, result):
    ax.set(xlabel="Spearman ρ", xlim=(-1.05, 1.05))
    associations = result["summary"]["sensitivity"]
    outputs = ("east_rho", "north_rho", "distance_rho")
    if not any(item[key] is not None for item in associations for key in outputs):
        _empty(ax, "样本不足或参数、落点指标没有变化，无法计算秩相关")
        return

    y = np.arange(len(associations))
    for i, (key, label, color) in enumerate(zip(
        outputs, ("东向落点", "北向落点", "离发射点距离"), (_COLOR, "#467fb6", _ACCENT),
    )):
        rows = [j for j, item in enumerate(associations) if item[key] is not None]
        ax.barh(y[rows] + (i - 1) * 0.23, [associations[j][key] for j in rows],
                height=0.21, label=label, color=color)
    ax.set_yticks(y, [item["label"] for item in associations])
    ax.invert_yaxis()
    ax.axvline(0, color="#243c51", linewidth=0.75)
    ax.grid(axis="x", alpha=0.25)
    ax.legend(loc="lower right")


def make_figure(result, kind):
    """Build a backend-neutral Figure for the existing plot renderer."""
    if kind not in PLOT_TITLES:
        raise ValueError(f"未知落点散布图表：{kind}")
    Figure = _figure_class()
    fig = Figure(figsize=(9, 5.5), dpi=100, facecolor="white", layout="constrained")
    ax = fig.subplots()
    ax.set_title(PLOT_TITLES[kind])
    if kind == "dispersion_sensitivity":
        _sensitivity(ax, result)
    else:
        landed = valid_landings(result["trials"])
        if kind == "dispersion_scatter":
            _scatter(ax, result, landed)
        else:
            _deployment(ax, result, landed)
    return fig


def _display(value, format_spec=".4g"):
    return "—" if value is None else format(value, format_spec)


def _with_population(result):
    summary=result['summary']
    return summary if 'low_risk' in summary else summarize_trials(result['trials'],result['config'])


def _table(headers, rows):
    def cells(tag, row):
        return "<tr>" + "".join(f"<{tag}>{html.escape(str(value))}</{tag}>" for value in row) + "</tr>"

    return ("<table><thead>" + cells("th", headers) + "</thead><tbody>"
            + "".join(cells("td", row) for row in rows) + "</tbody></table>")


def _notice_rates(result):
    return result['summary'].get('model_notice_rates') or from_landings(numerical_landings(result['trials']))


def _notices_html(result):
    rates=_notice_rates(result)
    if not any(rates[0][k]['assessed'] for k in CHANNELS):
        return '<p>模型敏感度出现率未评估。需开启逐次比较并取得完整的配对结果。</p>'
    return ('<h3>按离轨攻角分组的模型敏感度提示</h3>'
            '<p>单元格为提示数 / 该项已评估数（出现率）。按主计算的离轨攻角分组，'
            '区间含下限。模式比较标准与兼容计算，阻尼比较当前模式的两种气动阻尼。'
            '任一提示每次最多计一次。未评估不计入分母。出现率不代表实飞超差概率。</p>'
            '<div style="overflow-x:auto">'+_table(('离轨攻角','数值落地',*CHANNELS.values()),
                                                  table_rows(rates))+'</div>')


def _summary_html(result):
    summary = _with_population(result)
    counts = summary["counts"]
    incomplete = result["requested"] - result["completed"]
    completed_title = "已取消" if result["cancelled"] else "椭圆面积已收敛，提前结束" if result.get('converged') else "计算结束"
    count_table = _table(
        ("请求", "已完成", "未完成", "有效落点", "数值失败", "未落地", "落地但超出模型适用条件"),
        [(result["requested"], result["completed"], incomplete, counts["valid_landings"],
          counts["failed"], counts["non_landed"], counts["invalid_model"])],
    )
    output = f"<h2>试验状态</h2><p>{completed_title} · 随机种子 {result['config']['seed']}</p>{count_table}"
    from .compatibility import LABELS
    model=result.get('project',{}).get('attitude',{}).get('physics','standard')
    output+='<p>物理模型 · '+LABELS.get(model,'未知')+'</p>'
    if summary.get('damping_groups'):
        output+='<p>仅气动阻尼按等概率独立抽样。两组中心差包含抽样波动，权重未经实飞标定。</p>'
        output+=_table(('气动阻尼','落地样本','东向均值 / m','北向均值 / m'),
                       [(label,g['count'],_display(g['east_m']),_display(g['north_m']))
                        for key,label in [('linear','线性'),('reference','参考')]
                        for g in [summary['damping_groups'][key]]])
    layers=summary['layers']
    risk=layers['error_risk']
    calibration=layers['calibration']
    low=summary['low_risk']
    output+=_table(('数值落地','适用范围内','模型敏感度（低 / 高 / 未评估）','标定范围（内 / 外 / 未评估）'),
                   [(layers['numerical'],layers['in_scope'],
                     f"{risk['low']} / {risk['high']} / {risk['unassessed']}",
                     f"{calibration['inside']} / {calibration['outside']} / {calibration['unassessed']}")])
    output+='<p>模型敏感度与标定统计以全部数值落点为分母。高敏感度和标定外推仅作标注，未评估不计入低敏感度。</p>'
    if low['ellipse']:
        e=low['ellipse']
        output+=f"<p>低敏感度子集椭圆（{low['count']} 组） 半长轴 {e['semi_major_m']:.3g} m，半短轴 {e['semi_minor_m']:.3g} m，样本内覆盖 {e['coverage']:.1%}。{'拆分保形估计' if e['predictive'] else '仅作描述'}。</p>"
    else:
        output+='<p>低敏感度子集为空，无法估计该子集椭圆。</p>'
    output+=_notices_html(result)
    all_landings, selection = summary['all_landings'], summary['selection']
    output += (f"<p class='selection'>有效样本比例 {_display(selection['valid_fraction_completed'], '.1%')}"
               f"（{counts['valid_landings']}/{counts['completed']} 次已完成）；"
               f"占全部数值落点 {_display(selection['valid_fraction_landed'], '.1%')}"
               f"（{counts['valid_landings']}/{all_landings['count']}）。<br>"
               f"有效样本95%椭圆覆盖全部数值落点的比例："
               f"{_display(selection['valid_ellipse_coverage_all_landings'], '.1%')}。</p>"
               "<p>筛选可能排除漂移更大的轨迹，不能用有效样本椭圆代替全部样本范围。"
               "全部数值落点含越界诊断点，位置本身存在模型不确定性；失败和未落地试验不在范围内。</p>")
    output += '<h2>全部数值落点范围（含越界诊断点）</h2>'
    if bounds := all_landings['bounds']:
        output += _table(('数量','东向最小 / m','东向最大 / m','北向最小 / m','北向最大 / m','最远距离 / m','95%半径 / m'),
            [(all_landings['count'],*(_display(bounds[k]) for k in ('east_min_m','east_max_m','north_min_m','north_max_m')),
              _display(all_landings['max_distance_m']),_display(all_landings['radius95_m']))])
        full=all_landings['ellipse']
        output += (f"<p>全部数值落点95%椭圆：半长轴 {full['semi_major_m']:.4g} m，半短轴 {full['semi_minor_m']:.4g} m，"
                   f"样本内覆盖 {full['coverage']:.1%}（{'拆分保形估计' if full.get('predictive') else '仅描述'}）。100% 范围采用上表坐标极值。</p>")
    else:
        output += '<p>没有取得数值落点，不能给出范围。</p>'
    if summary.get('validity'):
        from .validity import dispersion_lines
        output += '<h2>模型有效性与发射条件</h2><pre>'+html.escape('\n'.join(dispersion_lines(summary['validity'])))+'</pre>'
    ellipse = summary["ellipse"]
    if ellipse:
        output += (
            f"<h2>有效样本落点统计（条件统计）</h2><p>质心（东，北）："
            f"（{ellipse['center_east_m']:.4g}，{ellipse['center_north_m']:.4g}）m。"
            f"最远落点：{summary['max_distance_m']:.4g} m。"
            f"离发射点的 95% 样本半径：{summary['radius95_m']:.4g} m。</p>"
            f"<p>椭圆样本内覆盖 {ellipse['coverage']:.1%}（{'拆分保形估计' if ellipse.get('predictive') else '仅描述'}）。"
            f"长半轴 {ellipse['semi_major_m']:.4g} m，短半轴 {ellipse['semi_minor_m']:.4g} m，"
            f"由正东逆时针旋转 {ellipse['angle_deg']:.4g}°。</p>"
        )
    else:
        output += "<h2>有效样本落点统计（条件统计）</h2><p>没有有效落点。</p>"
    deployment = summary["deployment"]
    output += f"<h2>开伞高度</h2><p>有效落点中未开伞 {counts['no_deployment']} 次。</p>"
    if deployment:
        output += _table(
            ("已开伞", "均值 / m", "总体标准差 / m", "P05 / m", "P50 / m", "P95 / m", "最小 / m", "最大 / m"),
            [(deployment["count"], *(_display(deployment[key]) for key in
              ("mean_m", "std_m", "p05_m", "p50_m", "p95_m", "min_m", "max_m")))],
        )
    else:
        output += "<p>没有符合统计条件的开伞记录。</p>"
    if summary["risks"]:
        output += "<h2>风险区</h2><p>各区独立计数，命中率分母为全部有效落点。</p>" + _table(
            ("名称", "半径 / m", "命中 / 有效落点", "命中率", "Wilson 95% 区间"),
            [(zone["name"], _display(zone["radius_m"]), f"{zone['hits']} / {zone['total']}",
              _display(zone["fraction"], ".2%"),
              f"{_display(zone['ci95_low'], '.2%')} 至 {_display(zone['ci95_high'], '.2%')}")
             for zone in summary["risks"]],
        )
        output += '<p>全部数值落点口径（含越界诊断，仅为本次计算频率）：</p>'+_table(
            ('名称','命中 / 全部数值落点','命中率'),
            [(z['name'],f"{z['hits']} / {z['total']}",_display(z['fraction'],'.2%')) for z in all_landings['risks']])
    return output


def _report_html(result, geographic):
    project = result["project"]
    name = html.escape(project["name"])
    plots = "".join(f'<h2>{title}</h2><a href="{kind}.svg"><img src="{kind}.png" alt="{title}"></a>'
                    for kind, title in PLOT_TITLES.items())
    maps = (' · <a href="map.html">地理位置</a> · <a href="landing.geojson">GeoJSON</a>'
            ' · <a href="landing.kml">KML</a>') if geographic else ""
    config = html.escape(json.dumps(result["config"], indent=2, ensure_ascii=False, allow_nan=False))
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{name} · 落点散布 · {APP_NAME}</title><style>{_STYLES}</style></head><body>
<h1>{name} · 落点散布</h1><p>{'A 档落点不可靠。' if result['config'].get('attitude_mode')=='A' else ''}{EXPERIMENTAL_NOTICE}</p>
<p>{APP_NAME} 版本 {html.escape(result['version'])} · {html.escape(result['created_at'])}</p>
<p>{html.escape(project.get('notes', ''))}</p><p>{MODEL_NOTE}</p><p>{STATISTICS_NOTE}</p>
{_summary_html(result)}
{plots}
<h2>数据文件</h2><p><a href="trials.csv">逐次试验 CSV</a> · <a href="model_sensitivity_by_angle.csv">分层提示率 CSV</a> · <a href="result.json">完整结果 JSON</a>{maps}</p>
<details><summary>本次输入</summary><pre>{config}</pre></details>
</body></html>"""


def _coordinate(latitude, longitude, east_angle, north_angle):
    """Return [longitude, latitude] from tangent-plane angular offsets."""
    lat, lon = radians(latitude), radians(longitude)
    distance = hypot(east_angle, north_angle)
    bearing = atan2(east_angle, north_angle)
    lat_end = asin(max(-1.0, min(1.0, sin(lat) * cos(distance) + cos(lat) * sin(distance) * cos(bearing))))
    lon_end = lon + atan2(sin(bearing) * sin(distance) * cos(lat), cos(distance) - sin(lat) * sin(lat_end))
    return [(degrees(lon_end) + 180) % 360 - 180, degrees(lat_end)]


def _outline(east, north, major, minor, angle, segments=72):
    theta = radians(angle)
    dx, dy = cos(theta), sin(theta)
    points = []
    for i in range(segments):
        phase = tau * i / segments
        along, across = major * cos(phase), minor * sin(phase)
        points.append((east + (dx * along - dy * across), north + (dy * along + dx * across)))
    return points + points[:1]


def _split_antimeridian(points):
    segments = [[points[0]]]
    for start, end in zip(points, points[1:]):
        lon_start, lat_start = start
        lon_end, lat_end = end
        jump = lon_end - lon_start
        if abs(jump) > 180:
            edge = -180.0 if jump > 0 else 180.0
            before = edge - lon_start
            fraction = before / (before + (lon_end + edge))
            latitude = lat_start + fraction * (lat_end - lat_start)
            segments[-1].append([edge, latitude])
            segments.append([[-edge, latitude]])
        segments[-1].append(end)
    return segments


def _geographic_features(result):
    config = result["config"]
    latitude, longitude = config["latitude_deg"], config["longitude_deg"]
    features = []

    def add(name, kind, geometry, angular_offsets, **properties):
        points = [_coordinate(latitude, longitude, east, north) for east, north in angular_offsets]
        if geometry == "Point":
            points = points[0]
        else:
            segments = _split_antimeridian(points)
            if len(segments) > 1:
                geometry, points = "MultiLineString", segments
        features.append({
            "type": "Feature", "geometry": {"type": geometry, "coordinates": points},
            "properties": {"name": name, "kind": kind, **properties},
        })

    def add_point(name, kind, east, north, **properties):
        add(name, kind, "Point", [(east / _EARTH_RADIUS_M, north / _EARTH_RADIUS_M)], **properties)

    add_point("发射点", "launch", 0, 0)
    for row in numerical_landings(result["trials"]):
        kind='landing' if row['valid'] else 'diagnostic'
        add_point(f"试验 {row['index']}"+('（越界诊断）' if not row['valid'] else ''), kind,
                  row["east_m"], row["north_m"], index=row["index"],valid=row['valid'])
    summary=_with_population(result)
    for ellipse, kind, name in ((summary['ellipse'],'ellipse','有效样本95%椭圆（条件统计）'),
                               (summary['all_landings']['ellipse'],'all_ellipse','全部数值落点95%椭圆'),
                               (summary['low_risk']['ellipse'],'low_risk_ellipse','低敏感度子集椭圆')):
        if not ellipse:continue
        east, north = ellipse["center_east_m"], ellipse["center_north_m"]
        if kind=='ellipse':add_point("有效落点质心", "center", east, north)
        if ellipse["rank"]:
            outline = _outline(east / _EARTH_RADIUS_M, north / _EARTH_RADIUS_M,
                               ellipse["semi_major_m"] / _EARTH_RADIUS_M, ellipse["semi_minor_m"] / _EARTH_RADIUS_M,
                               ellipse["angle_deg"], segments=2 if ellipse["rank"] == 1 else 72)
            if ellipse["rank"] == 1:
                outline.pop()
            add(name, kind, "LineString", outline, coverage=ellipse["coverage"])
    bounds=summary['all_landings']['bounds']
    if bounds:
        outline=[(bounds[e]/_EARTH_RADIUS_M,bounds[n]/_EARTH_RADIUS_M) for e,n in (
            ('east_min_m','north_min_m'),('east_max_m','north_min_m'),('east_max_m','north_max_m'),
            ('east_min_m','north_max_m'),('east_min_m','north_min_m'))]
        add('全部数值落点范围（100%）','all_bounds','LineString',outline)
    for zone in result["summary"]["risks"]:
        east, north, radius = zone["east_m"], zone["north_m"], zone["radius_m"]
        angle = radius / _EARTH_RADIUS_M
        add(zone["name"], "risk", "LineString",
            _outline(east / _EARTH_RADIUS_M, north / _EARTH_RADIUS_M, angle, angle, 0), radius_m=radius)
    return {"type": "FeatureCollection", "features": features, "description": _GEOGRAPHIC_NOTE}


def _write_kml(result, features, target):
    root = ElementTree.Element("kml", xmlns="http://www.opengis.net/kml/2.2")
    document = ElementTree.SubElement(root, "Document")
    ElementTree.SubElement(document, "name").text = _XML_INVALID.sub("\ufffd", result["project"]["name"])
    ElementTree.SubElement(document, "description").text = _GEOGRAPHIC_NOTE

    def add_coordinates(parent, kind, coords):
        node = ElementTree.SubElement(parent, kind)
        ElementTree.SubElement(node, "coordinates").text = " ".join(f"{lon:.10f},{lat:.10f},0" for lon, lat in coords)

    for kind, color in (("ellipse", "ff2676b2"), ('all_ellipse','ff3333b5'),('all_bounds','ff766b63'), ("risk", "ff3030bc")):
        style = ElementTree.SubElement(document, "Style", id=kind)
        line = ElementTree.SubElement(style, "LineStyle")
        ElementTree.SubElement(line, "color").text = color
        ElementTree.SubElement(line, "width").text = "2"
    for feature in features["features"]:
        properties, geometry = feature["properties"], feature["geometry"]
        placemark = ElementTree.SubElement(document, "Placemark")
        ElementTree.SubElement(placemark, "name").text = _XML_INVALID.sub("\ufffd", properties["name"])
        coords = geometry["coordinates"]
        if geometry["type"] == "Point":
            add_coordinates(placemark, "Point", [coords])
        else:
            ElementTree.SubElement(placemark, "styleUrl").text = "#" + properties["kind"]
            if geometry["type"] == "MultiLineString":
                parent = ElementTree.SubElement(placemark, "MultiGeometry")
                for segment in coords:
                    add_coordinates(parent, "LineString", segment)
            else:
                add_coordinates(placemark, "LineString", coords)
    ElementTree.ElementTree(root).write(target, encoding="utf-8", xml_declaration=True)


# Build the geographic view from the embedded GeoJSON. All user strings stay in
# textContent; no basemap images, remote scripts or tiles are needed to view it.
_MAP_SCRIPT = """
const {features} = JSON.parse(document.getElementById('map-data').textContent);
const svg = document.getElementById('map');
const [lon0, lat0] = features[0].geometry.coordinates;
const aspect = Math.cos(lat0 * Math.PI / 180);
const project = ([lon, lat]) => [((lon - lon0 + 540) % 360 - 180) * aspect, lat0 - lat];
let xMin = 0, xMax = 0, yMin = 0, yMax = 0;
const points = features.flatMap(({geometry, properties}) => {
  const coords = geometry.coordinates;
  const lines = geometry.type === 'MultiLineString' ? coords : [geometry.type === 'Point' ? [coords] : coords];
  return lines.map(line => {
    const xy = line.map(project);
    for (const [x, y] of xy) {
      xMin = Math.min(xMin, x); xMax = Math.max(xMax, x);
      yMin = Math.min(yMin, y); yMax = Math.max(yMax, y);
    }
    return {coords: line, xy, properties};
  });
});
const span = Math.max(xMax - xMin, yMax - yMin, 0.00005) * 1.2;
const width = span * 1.35;
const initial = [(xMin + xMax - width) / 2, (yMin + yMax - span) / 2, width, span];
const ns = 'http://www.w3.org/2000/svg';
const colors = {launch:'#243c51', landing:'#087f8c', diagnostic:'#b53333', center:'#b27626', ellipse:'#b27626', all_ellipse:'#b53333', all_bounds:'#636b76', risk:'#b53333'};
for (const {coords, xy, properties} of points) {
  const dot = xy.length === 1;
  const item = document.createElementNS(ns, dot ? 'circle' : 'polyline');
  item.setAttribute('stroke', colors[properties.kind]);
  item.setAttribute('stroke-width', properties.kind === 'landing' ? '3' : dot ? '7' : '2');
  item.setAttribute('vector-effect', 'non-scaling-stroke');
  if (properties.kind === 'all_ellipse') item.setAttribute('stroke-dasharray','6 4');
  if (properties.kind === 'all_bounds') item.setAttribute('stroke-dasharray','2 4');
  item.setAttribute('fill', dot ? colors[properties.kind] : 'none');
  if (dot) {
    item.setAttribute('cx', xy[0][0]);
    item.setAttribute('cy', xy[0][1]);
    item.setAttribute('r', span * 1e-8);
  } else {
    item.setAttribute('points', xy.map(p => p.join(',')).join(' '));
  }
  const title = document.createElementNS(ns, 'title');
  title.textContent = properties.name + (dot ? ' · ' + coords[0].map(v => v.toFixed(6)).join(', ') : '');
  item.append(title);
  svg.append(item);
}
let view = [...initial];
const redraw = () => svg.setAttribute('viewBox', view.join(' '));
function zoom(factor) {
  const [x, y, w, h] = view;
  if (w * factor < width / 64 || w * factor > width * 8) return;
  view = [x + w * (1 - factor) / 2, y + h * (1 - factor) / 2, w * factor, h * factor];
  redraw();
}
document.getElementById('zoom-in').addEventListener('click', () => zoom(0.5));
document.getElementById('zoom-out').addEventListener('click', () => zoom(2));
document.getElementById('reset').addEventListener('click', () => { view = [...initial]; redraw(); });
redraw();
"""


def _map_html(result, geographic):
    config = result["config"]
    longitude, latitude = config["longitude_deg"], config["latitude_deg"]
    name = html.escape(result["project"]["name"])
    payload = json.dumps(geographic, ensure_ascii=True, allow_nan=False)
    payload = payload.replace("<", r"\u003c").replace(">", r"\u003e").replace("&", r"\u0026")
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{name} · 地理位置 · {APP_NAME}</title><style>{_STYLES}
#map{{width:100%;height:auto;aspect-ratio:1.35;background:#f3f7f8;border:1px solid #ccd8df}}
button{{margin-right:8px;padding:5px 12px}}.legend{{display:flex;flex-wrap:wrap;gap:16px}}
.legend span{{border-left:4px solid;padding-left:6px}}</style></head>
<body><p><a href="report.html">返回落点散布报告</a></p><h1>{name} · 地理位置</h1>
<p>发射点经度 {longitude:.6f}°，纬度 {latitude:.6f}°。图中上方为北。{_GEOGRAPHIC_NOTE}</p>
<div><button type="button" id="zoom-in">放大</button><button type="button" id="zoom-out">缩小</button>
<button type="button" id="reset">复位</button></div>
<p class="legend"><span style="border-color:#243c51">发射点</span>
<span style="border-color:#087f8c">有效落点</span><span style="border-color:#b27626">质心及样本覆盖椭圆</span>
<span style="border-color:#b53333">越界落点及全部样本椭圆</span><span style="border-color:#636b76">全部数值落点范围</span>
<span style="border-color:#b53333">用户风险区</span></p>
<svg id="map" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="经纬度落点图"></svg>
<p><a href="https://www.openstreetmap.org/?mlat={latitude:.6f}&amp;mlon={longitude:.6f}#map=16/{latitude:.6f}/{longitude:.6f}">
在 OpenStreetMap 查看发射点</a></p>
{_summary_html(result)}
<p>{MODEL_NOTE} {STATISTICS_NOTE}</p>
<script id="map-data" type="application/json">{payload}</script><script>{_MAP_SCRIPT}</script>
</body></html>"""


def _csv_cell(value):
    if isinstance(value, str) and (
        value.startswith(("\t", "\r", "\n"))
        or _FORMULA_PREFIX.match(value)
    ):
        return "'" + value
    return value


def export_dispersion(result, directory):
    """Write an offline report and optional geographic views, then return report.html."""
    from matplotlib.backends.backend_agg import FigureCanvasAgg

    json_text = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False)
    config = result["config"]
    has_coordinates = config["latitude_deg"] is not None and config["longitude_deg"] is not None
    geographic = _geographic_features(result) if has_coordinates else None
    out = Path(directory)
    out.mkdir(parents=True, exist_ok=True)
    manifest = out / '.nebula-dispersion-artifacts.json'
    owned = {}
    try:
        prior = json.loads(manifest.read_text(encoding='utf-8'))
        if isinstance(prior, dict) and prior.get('producer') in (APP_NAME + '.dispersion', 'NebulaRocket.dispersion'):
            owned = prior.get('geographic_sha256', {})
            if not isinstance(owned, dict):
                owned = {}
    except (OSError, ValueError):
        pass
    (out / "result.json").write_text(json_text, encoding="utf-8")
    with (out / "trials.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(_TRIAL_COLUMNS + _INPUT_COLUMNS)
        for row in result["trials"]:
            fields={**(row.get('assessment') or {}),**row}
            values = [fields.get(key) for key in _TRIAL_COLUMNS] + [row["inputs"].get(key) for key in _INPUT_COLUMNS]
            writer.writerow([_csv_cell(value) for value in values])

    with (out / "model_sensitivity_by_angle.csv").open("w",encoding="utf-8-sig",newline="") as stream:
        csv.writer(stream).writerows(csv_rows(_notice_rates(result)))

    for kind in PLOT_TITLES:
        fig = make_figure(result, kind)
        FigureCanvasAgg(fig)
        fig.savefig(out / f"{kind}.png", dpi=150)
        fig.savefig(out / f"{kind}.svg")
        fig.clear()

    if geographic is not None:
        (out / "landing.geojson").write_text(json.dumps(geographic, ensure_ascii=False, allow_nan=False), encoding="utf-8")
        _write_kml(result, geographic, out / "landing.kml")
        (out / "map.html").write_text(_map_html(result, geographic), encoding="utf-8")
    else:
        # Delete only unchanged files whose hashes were recorded by a previous
        # successful export. A filename alone never establishes ownership.
        for filename in ("landing.geojson", "landing.kml", "map.html"):
            artifact = out / filename
            if (filename in owned and artifact.is_file() and not artifact.is_symlink()
                    and hashlib.sha256(artifact.read_bytes()).hexdigest() == owned[filename]):
                artifact.unlink()

    report = out / "report.html"
    report.write_text(_report_html(result, geographic is not None), encoding="utf-8")
    hashes = ({name: hashlib.sha256((out/name).read_bytes()).hexdigest()
               for name in ('landing.geojson', 'landing.kml', 'map.html')}
              if geographic is not None else {})
    manifest.write_text(json.dumps(dict(producer=APP_NAME + '.dispersion', geographic_sha256=hashes)),
                        encoding='utf-8')
    return report
