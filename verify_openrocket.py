"""调用本机 OpenRocket 23.09 核心进行独立对照，不改写安装文件。"""
import copy
import argparse
import csv
import json
import os
import math
import shutil
import subprocess
from pathlib import Path
import numpy as np
from rocket.project import default_project, save_project
from rocket.motor import build_motor
from rocket.pipeline import run_project

ROOT=Path(__file__).parent.resolve()


def make_properties(p,matched,mass_step_s=.002):
    b,m=p['body'],p['motor'];motor=build_motor(p)
    parts=b['parts'];dry=sum(x['mass_kg'] for x in parts)
    values={'name':p['name'],'matched':str(matched).lower(),'diameter':b['diameter_m'],'length':b['length_m'],
            'nose':b['nose_length_m'],'fin_count':b['fin_count'],'fin_root':b['fin_root_m'],
            'fin_tip':b['fin_tip_m'],'fin_span':b['fin_span_m'],'fin_sweep':b['fin_sweep_m'],
            'fin_position':b['fin_position_m'],'airframe_mass':dry,
            'airframe_cg':sum(x['mass_kg']*x['position_m'] for x in parts)/dry,
            'motor_position':m['position_m'],'motor_dry':m['dry_mass_kg'],
            'fin_thickness':b.get('fin_thickness_m', .001),
            'fin_profile':b.get('fin_profile', 'square'),
            'rail':p['launch']['rail_length_m'],'altitude':p['launch']['altitude_m'],'cd':b['drag_coefficient']}
    values.update(nose_shape=b.get('nose_shape','conical'),transition_length=b.get('transition_length_m',0.),
                  transition_position=b.get('transition_position_m') if b.get('transition_position_m') is not None else b['length_m']-b.get('transition_length_m',0.),
                  aft_diameter=b.get('aft_diameter_m') or b['diameter_m'],
                  lug_count=b.get('launch_lug_count',0),lug_outer=b.get('launch_lug_outer_diameter_m',.005),
                  lug_inner=b.get('launch_lug_inner_diameter_m',.003),lug_length=b.get('launch_lug_length_m',.02))
    times=np.unique(np.r_[motor.time,np.arange(0,motor.duration,mass_step_s)])
    rows=[motor.at(float(t)) for t in times]
    values['times']=','.join(f'{t:.12g}' for t in times)
    values['forces']=','.join(f'{row[0]:.12g}' for row in rows)
    values['remaining']=','.join(f'{row[1]:.12g}' for row in rows)
    return '\n'.join(f'{k}={v}' for k,v in values.items())


def scenarios():
    for name,scale,cd,alt in [('baseline',1,.5,0),('light',.7,.5,0),('heavy',1.4,.5,0),
                               ('low_drag',1,.25,0),('high_drag',1,.9,0),('altitude_2500',1,.5,2500)]:
        p=default_project();p['name']=name;p['recovery']['mode']='none'
        p['body']['drag_model']='constant'
        p['body']['drag_coefficient']=cd;p['launch']['altitude_m']=alt
        for part in p['body']['parts']:
            part['mass_kg']*=scale
        yield name,p


def compare_drag_trace(directory,result):
    """Compare on the reference time grid, without fitting Cd or shifting time."""
    flight=result['flight'];samples=flight['samples']
    apex=next(e['time_s'] for e in flight['events'] if e['event']=='apogee')
    with open(directory/'trajectory.csv',encoding='utf-8') as stream:
        native=[{k:float(v) for k,v in row.items()} for row in csv.DictReader(stream)]
    rows=[]
    times=[s['time_s'] for s in samples]
    def at(key,time):
        return float(np.interp(time,times,[s[key] for s in samples]))
    for reference in native:
        time=reference['time_s']
        if time <= 0 or time > apex or reference['velocity_m_s'] <= 1 or not math.isfinite(reference['cd']):
            continue
        row={'time_s':time,'native_cd':reference['cd'],'estimated_cd':at('cd_body',time),
             'reference_speed_m_s':reference['velocity_m_s']}
        for key in ('cd_friction','cd_base'):
            row['native_'+key]=reference[key]
            row['estimated_'+key]=at(key,time)
        row['native_cd_pressure']=reference['cd_pressure']
        row['estimated_cd_pressure']=sum(at(key,time) for key in
                                        ('cd_nose_pressure','cd_nose_wave','cd_fin_pressure','cd_launch_lug','cd_fin_interference'))
        for key in ('cd_body_friction','cd_fin_friction','cd_nose_pressure','cd_nose_wave','cd_fin_leading','cd_fin_trailing','cd_launch_lug'):
            row[key]=at(key,time)
        rows.append(row)
    if not rows:
        raise RuntimeError('OpenRocket 未输出可比较的上升段 Cd')
    with open(directory/'drag_comparison.csv','w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
    weights=np.array([row['reference_speed_m_s']**2 for row in rows])
    weights/=np.sum(weights)
    ref=np.array([row['native_cd'] for row in rows]);estimated=np.array([row['estimated_cd'] for row in rows])
    difference=estimated-ref
    metrics={'cd_velocity_squared_weighted_relative_rmse':float(np.sqrt(np.sum(weights*difference*difference))/np.sum(weights*ref)),
             'cd_max_absolute_difference':float(np.max(abs(difference))),
             'cd_compared_points':len(rows)}
    from rocket.report import _figure_class
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    fig=_figure_class()(figsize=(11,7),layout='constrained')
    for ax,key,label in zip(fig.subplots(2,2).flat,('cd','cd_friction','cd_pressure','cd_base'),('总 Cd','摩擦阻力','压差与波阻','底阻')):
        ax.plot([r['time_s'] for r in rows],[r['native_'+key] for r in rows],label='OpenRocket 23.09',color='#788792')
        ax.plot([r['time_s'] for r in rows],[r['estimated_'+key] for r in rows],label='几何估算',color='#087f8c')
        ax.set(xlabel='时间 / s',ylabel=label);ax.grid(alpha=.2);ax.legend(fontsize=8)
    FigureCanvasAgg(fig);fig.savefig(directory/'drag_comparison.png',dpi=150);fig.clear()
    return metrics


def main():
    parser = argparse.ArgumentParser(description='使用 OpenRocket 23.09 生成对照结果')
    parser.add_argument('--install', type=Path, default=os.environ.get('OPENROCKET_HOME'),
                        help='包含 OpenRocket.jar 的安装目录，也可设置 OPENROCKET_HOME')
    parser.add_argument('--ecj', type=Path, help='可选 Eclipse Java 编译器 JAR，用于没有 JDK 17 的环境')
    parser.add_argument('--java', type=Path, help='Java 17 可执行文件，可使用 OpenRocket 附带运行时')
    parser.add_argument('--aero-target', type=float, default=.05, help='几何估算最高点相对差上限，默认 0.05')
    parser.add_argument('--output', type=Path, default=ROOT/'validation/openrocket')
    parser.add_argument('--first', action='store_true', help='仅运行基准工况的两种对照模式')
    args = parser.parse_args()
    if args.install is None:
        parser.error('请通过 --install 或 OPENROCKET_HOME 指定 OpenRocket 23.09 安装目录')
    jar = args.install.resolve()/'OpenRocket.jar'
    if not jar.is_file():
        parser.error(f'找不到 {jar}')
    bundled_java = jar.parent/'jre/bin/java.exe'
    java = str(args.java.resolve()) if args.java else str(bundled_java) if bundled_java.is_file() else shutil.which('java')
    if not java:
        parser.error('找不到 Java 17。请安装 JDK 17 或使用 OpenRocket 自带的 Java 运行时')
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    compiler = [java, '-jar', str(args.ecj.resolve()), '-17'] if args.ecj else ['javac', '--release', '17']
    try:
        subprocess.run(compiler + ['-encoding', 'UTF-8', '-cp', str(jar), '-d', str(out),
                                  str(ROOT/'tools/OpenRocketReference.java')], check=True)
    except (OSError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f'Java 适配器编译失败，请检查 JDK 17 或 --ecj 参数。\n{exc}\n')
    results=[]
    selected=list(scenarios())[:1] if args.first else list(scenarios())
    for name,p in selected:
        app=run_project(p)
        summary=app['flight']['summary']
        estimated_project=copy.deepcopy(p)
        estimated_project['body']['drag_model']='geometry'
        estimated_result=run_project(estimated_project)
        estimated=estimated_result['flight']['summary']
        for matched in [True,False]:
            case=out/(name+('_matched' if matched else '_native'))
            case.mkdir(exist_ok=True)
            save_project(p,case/'project.json')
            (case/'input.properties').write_text(make_properties(p,matched),encoding='utf-8')
            cmd=[java,'-Djava.awt.headless=true','-Dfile.encoding=UTF-8',
                 '-Djava.util.prefs.userRoot='+str(out/'preferences'),
                 '--add-opens=java.base/java.lang=ALL-UNNAMED',
                 '-cp',os.pathsep.join((str(out),str(jar))),'OpenRocketReference',
                 str(case/'input.properties'),str(case)]
            run=subprocess.run(cmd,capture_output=True,encoding='utf-8',errors='replace',timeout=120)
            (case/'run.log').write_text(run.stdout+'\n'+run.stderr,encoding='utf-8')
            if run.returncode:
                print(run.stderr[-5000:]);raise SystemExit(run.returncode)
            with open(case/'summary.csv',encoding='utf-8') as f:
                ref={k:float(v) for k,v in next(csv.DictReader(f)).items()}
            apex_error=abs(summary['apogee_m']/ref['apogee_m']-1)
            speed_error=abs(summary['max_speed_m_s']/ref['max_ascent_speed_m_s']-1)
            row={'case':name,'mode':'matched_constant_cd' if matched else 'native_extended_barrowman',
                 'app_apogee_m':summary['apogee_m'],'openrocket_apogee_m':ref['apogee_m'],
                 'apogee_relative_difference':apex_error,'app_max_speed_m_s':summary['max_speed_m_s'],
                 'openrocket_max_ascent_speed_m_s':ref['max_ascent_speed_m_s'],
                 'speed_relative_difference':speed_error,'app_cp_m':app['analysis']['cp_m'],
                 'openrocket_cp_at_mach0_m':ref['cp_m'],'app_initial_mass_kg':app['analysis']['initial_mass_kg'],
                 'openrocket_initial_mass_kg':ref['initial_mass_kg'],
                 'app_initial_cg_m':app['analysis']['cg_initial_m'],'openrocket_initial_cg_m':ref['initial_cg_m'],
                 'app_total_impulse_ns':app['motor']['total_impulse_ns'],'openrocket_total_impulse_ns':ref['total_impulse_ns'],
                 'matched_pass':apex_error<.01 and speed_error<.01 if matched else None}
            results.append(row)
            print(f"{name} {'matched' if matched else 'native'}: 高度差{apex_error:.3%}，速度差{speed_error:.3%}")
            if not matched:
                estimate_error=abs(estimated['apogee_m']/ref['apogee_m']-1)
                estimate_row={**row, 'mode':'estimated_geometry_vs_native',
                              'app_apogee_m':estimated['apogee_m'],
                              'apogee_relative_difference':estimate_error,
                              'app_max_speed_m_s':estimated['max_speed_m_s'],
                              'speed_relative_difference':abs(estimated['max_speed_m_s']/ref['max_ascent_speed_m_s']-1),
                              'matched_pass':None, 'aero_target_pass':estimate_error<=args.aero_target}
                estimate_row.update(compare_drag_trace(case,estimated_result))
                results.append(estimate_row)
                print(f"{name} geometry: 高度差{estimate_error:.3%}")
    (out/'comparison.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')
    with open(out/'comparison.csv','w',encoding='utf-8-sig',newline='') as f:
        fields=list(dict.fromkeys(key for row in results for key in row))
        writer=csv.DictWriter(f,fieldnames=fields);writer.writeheader();writer.writerows(results)
    if any(r['matched_pass'] is False or r.get('aero_target_pass') is False for r in results):
        raise SystemExit(1)


if __name__=='__main__':
    main()
