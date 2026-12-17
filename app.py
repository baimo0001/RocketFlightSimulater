import argparse
import json
import sys
from pathlib import Path

from rocket import APP_NAME


def _packaged_plot_cache():
    """One-folder builds can reuse matplotlib's font list at the same location."""
    if not getattr(sys, 'frozen', False) or not hasattr(sys, '_MEIPASS'):
        return
    import hashlib
    import os
    try:
        install = Path(sys._MEIPASS).resolve()
        executable = Path(sys.executable).resolve()
        if sys.platform == 'darwin' and install.parent == executable.parent.parent:
            parent = Path.home() / 'Library' / 'Caches'
        elif sys.platform == 'win32' and install.parent == executable.parent and os.getenv('LOCALAPPDATA'):
            parent = Path(os.environ['LOCALAPPDATA'])
        else:
            return
        key = hashlib.sha256(os.fsencode(install)).hexdigest()[:16]
        folder = parent / APP_NAME / 'matplotlib' / key
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        if os.access(folder, os.W_OK):
            os.environ['MPLCONFIGDIR'] = str(folder)
            if sys.platform == 'darwin':
                from rocket.plot_fonts import seed
                seed(install / 'rocket' / 'assets' / 'mpl', folder)
    except (OSError, RuntimeError):
        # Retain PyInstaller's private, temporary directory on read-only hosts.
        return


def main():
    _packaged_plot_cache()
    parser = argparse.ArgumentParser(prog=APP_NAME, description=f'{APP_NAME} · 模型火箭设计与仿真')
    parser.add_argument('--project', type=Path, help='载入 JSON 项目')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--platform-check', action='store_true', help='离线复算 100 组标准工况并核对平台差异')
    parser.add_argument('--check-output', type=Path, help='平台自检结果另存为新 JSON 文件')
    mode.add_argument('--run', action='store_true', help='无界面竖直飞行计算')
    mode.add_argument('--monte-carlo', type=int, metavar='N', help='无界面落点散布仿真次数')
    mode.add_argument('--calibrate',type=Path,metavar='CSV',help='导入高度计记录，标定全局阻力倍率 k')
    mode.add_argument('--leave-one-out',type=Path,metavar='JSON',help='按清单执行多次实飞的留一验证')
    mode.add_argument('--wind-scan',type=float,metavar='MAX_M_S',help='确定性风速扫描上限')
    mode.add_argument('--compare-ork',action='store_true',help='与导入ORK保存的仿真数据离线对照')
    parser.add_argument('--import-ork',type=Path,help='导入OpenRocket项目')
    parser.add_argument('--ork-engine',type=Path,help='手动指定单台发动机ENG文件')
    parser.add_argument('--ork-simulation',type=int,default=1,help='导入ORK的仿真配置序号，从1开始')
    parser.add_argument('--engine-directory',type=Path,action='append',default=[],help='用户ENG搜索目录')
    parser.add_argument('--site-rules',type=Path,help='场地规则档案JSON')
    parser.add_argument('--wind-step',type=float,default=1.,help='风速扫描步长')
    parser.add_argument('--wind-tolerance',type=float,default=.05,help='风速边界二分精度')
    parser.add_argument('--drag-model',choices=['constant','geometry'],help='选择阻力模型，保持项目原有 k')
    parser.add_argument('--thrust-csv',type=Path,help='标准推力 CSV 或 HX711 实测记录')
    parser.add_argument('--thrust-segment',help='HX711 采集段编号')
    parser.add_argument('--thrust-zero',type=float,default=0.,help='HX711 去皮推力 / N')
    parser.add_argument('--thrust-threshold',type=float,default=.1,help='HX711 区间识别阈值 / N')
    parser.add_argument('--time-column',help='高度计时间列名')
    parser.add_argument('--altitude-column',help='高度计高度列名')
    parser.add_argument('--time-unit',choices=['auto','s','ms'],default='auto')
    parser.add_argument('--altitude-unit',choices=['auto','m','ft','cm'],default='auto')
    parser.add_argument('--launch-time',type=float,help='记录时钟上的点火时间 / s，留空自动识别')
    parser.add_argument('--altitude-offset',type=float,help='发射点高度基准 / m，留空用地面中值')
    parser.add_argument('--median-window',type=int,default=5,help='中值滤波奇数窗口，1表示不滤波')
    parser.add_argument('--fit-method',choices=['apogee','curve'],default='apogee')
    parser.add_argument('--k-min',type=float,default=.05)
    parser.add_argument('--k-max',type=float,default=5.)
    parser.add_argument('--validation-flight',type=Path,action='append',default=[],help='用拟合后的 k 预测另一条记录，允许重复')
    parser.add_argument('--seed', type=int, help='蒙特卡洛随机种子')
    parser.add_argument('--workers', type=int, help='并行进程数，0为自动')
    parser.add_argument('--mc-config', type=Path, help='落点散布设置 JSON 或先前的 result.json')
    parser.add_argument('--export', type=Path, help='报告输出目录（与 --run 或 --monte-carlo 配合）')
    parser.add_argument('--demo', action='store_true', help='使用演示项目')
    parser.add_argument('--smoke-test', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--smoke-no-screenshots', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--smoke-dispersion', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--trials-jsonl', type=Path, help='固定次数散布逐行写入新文件，关闭自动停止，不生成汇总椭圆')
    args = parser.parse_args()
    if args.trials_jsonl and (args.monte_carlo is None or args.export):
        parser.error('--trials-jsonl 只适用于 --monte-carlo，不能与 --export 同用')
    if args.check_output and not args.platform_check:
        parser.error('--check-output 需要 --platform-check')
    if args.platform_check:
        from rocket.platform_check import main as platform_check
        return platform_check(args.check_output)
    from rocket.project import default_project, load_project, ProjectError
    try:
        p = load_project(args.project) if args.project else default_project()
        if args.import_ork:
            from rocket.ork_import import import_ork, compatibility_text, motor_search_paths
            from rocket.motor import read_eng
            selected=None
            if args.ork_engine:
                motors=read_eng(args.ork_engine)
                if len(motors)!=1:raise ProjectError('--ork-engine文件须包含单台发动机')
                selected=motors[0]
            directories=motor_search_paths(args.import_ork, args.engine_directory)
            imported=import_ork(args.import_ork,motor_directories=directories,motor_record=selected,simulation_index=args.ork_simulation-1)
            if imported['project'] is None:raise ProjectError(compatibility_text(imported['report']))
            p=imported['project']
        if args.site_rules:
            from rocket.launch_rules import validate_profile
            p['site_rules']=validate_profile(json.loads(args.site_rules.read_text(encoding='utf-8-sig')))
        if args.drag_model:
            p['body']['drag_model']=args.drag_model
        if args.thrust_csv:
            from rocket.measurements import inspect_csv
            from rocket.motor import read_curve
            data=inspect_csv(args.thrust_csv)
            p['motor']['mode']='curve';p['motor'].pop('measurement',None)
            if {'elapsed_ms','force_N'}.issubset(data['columns']):
                from rocket.thrust_import import read_hx711_curve
                imported=read_hx711_curve(args.thrust_csv,segment=args.thrust_segment,zero_force_n=args.thrust_zero,threshold_n=args.thrust_threshold)
                p['motor']['curve']=imported['curve'];p['motor']['measurement']=imported['measurement']
            else:
                p['motor']['curve']=read_curve(args.thrust_csv)
        if args.wind_scan is not None:
            from rocket.wind_scan import scan_wind, export_scan
            result=scan_wind(p,args.wind_scan,args.wind_step,args.wind_tolerance,args.workers or 0)
            if args.export:export_scan(result,args.export)
            if sys.stdout:print(json.dumps({k:v for k,v in result.items() if k not in ('project','rows','refinements')},ensure_ascii=False,indent=2))
            return 0
        if args.compare_ork:
            from rocket.ork_compare import compare_project, export_comparison
            result=compare_project(p)
            if args.export:export_comparison(result,args.export)
            if sys.stdout:print(json.dumps({'metrics':result['metrics'],'altitude_rmse_m':result['altitude_rmse_m'],'compatibility':result['compatibility']},ensure_ascii=False,indent=2))
            return 0
        if args.leave_one_out:
            from rocket.measurements import read_altimeter
            from rocket.calibration import leave_one_out
            manifest=json.loads(args.leave_one_out.read_text(encoding='utf-8-sig'))
            if not isinstance(manifest,list):
                raise ProjectError('留一清单需要飞行对象列表')
            flights=[]
            for item in manifest:
                if not isinstance(item,dict) or not isinstance(item.get('csv'),str):
                    raise ProjectError('每条留一记录需要 csv 路径和可选 project 路径')
                base=args.leave_one_out.parent
                project=load_project(base/item['project']) if item.get('project') else p
                columns={key:item[key] for key in ('time_column','altitude_column','time_unit','altitude_unit') if key in item}
                flight={'project':project,'record':read_altimeter(base/item['csv'],**columns)}
                flight.update({key:item[key] for key in ('launch_time_s','altitude_offset_m') if key in item})
                flights.append(flight)
            rows=leave_one_out(flights,k_bounds=(args.k_min,args.k_max),filter_window=args.median_window)
            output=json.dumps(rows,ensure_ascii=False,indent=2,allow_nan=False)
            if args.export:
                args.export.mkdir(parents=True,exist_ok=True)
                (args.export/'leave_one_out.json').write_text(output,encoding='utf-8')
            if sys.stdout:
                print(output)
            return 0
        if args.calibrate:
            from rocket.measurements import read_altimeter
            from rocket.calibration import fit_drag_scale,validate_transfer
            options=dict(time_column=args.time_column,altitude_column=args.altitude_column,
                         time_unit=args.time_unit,altitude_unit=args.altitude_unit)
            record=read_altimeter(args.calibrate,**options)
            result=fit_drag_scale(p,record,k_bounds=(args.k_min,args.k_max),method=args.fit_method,
                                 launch_time_s=args.launch_time,altitude_offset_m=args.altitude_offset,
                                 filter_window=args.median_window)
            result['validation_flights']=[validate_transfer(result['project'],read_altimeter(path,**options),
                                          filter_window=args.median_window) for path in args.validation_flight]
            if args.export:
                from rocket.report import export_report
                export_report(result,args.export)
            if sys.stdout:
                print(json.dumps({'k':result['calibration']['fitted_k'],**result['calibration']['metrics'],
                                  'validation_flights':result['validation_flights']},ensure_ascii=False,indent=2,allow_nan=False))
            return 0
        if args.monte_carlo is not None:
            import signal
            import threading
            from rocket.dispersion import run_dispersion
            config = {}
            if args.mc_config:
                config = json.loads(args.mc_config.read_text(encoding='utf-8-sig'))
                if isinstance(config, dict) and 'config' in config:
                    config = config['config']
                if not isinstance(config, dict):
                    raise ProjectError('散布设置：需要 JSON 参数对象')
            config['trials'] = args.monte_carlo
            if args.seed is not None:
                config['seed'] = args.seed
            if args.workers is not None:
                config['workers'] = args.workers
            cancel = threading.Event()
            previous_signal = signal.signal(signal.SIGINT, lambda *_: cancel.set())
            try:
                if args.trials_jsonl:
                    config['auto_stop'] = False
                    with args.trials_jsonl.open('x', encoding='utf-8', newline='\n') as stream:
                        def emit_trial(row):
                            stream.write(json.dumps(row, ensure_ascii=False, allow_nan=False,
                                                    separators=(',', ':')) + '\n')
                        result = run_dispersion(p, config, cancel=cancel, trial_sink=emit_trial)
                else:
                    result = run_dispersion(p, config, cancel=cancel)
            finally:
                signal.signal(signal.SIGINT, previous_signal)
            if args.export:
                from rocket.dispersion_report import export_dispersion
                export_dispersion(result, args.export)
            if sys.stdout:
                print(json.dumps(result['summary'], ensure_ascii=False, indent=2, allow_nan=False))
            return 130 if result['cancelled'] else 0
        if args.run:
            from rocket.pipeline import run_project
            result = run_project(p)
            if args.export:
                from rocket.report import export_report
                export_report(result, args.export)
            output = json.dumps(result['flight']['summary'], ensure_ascii=False, indent=2)
            if sys.stdout:
                print(output)
            return 0
        import tkinter as tk
        from rocket.gui import App
        if sys.platform == 'win32':
            import ctypes
            try:
                ctypes.windll.shcore.SetProcessDpiAwareness(1)
            except (AttributeError, OSError):
                pass
        root = tk.Tk()
        if sys.platform == 'win32':
            root.attributes('-alpha', 0)
        app = App(root, p)
        if sys.platform == 'win32':
            root.update_idletasks()
            root.attributes('-alpha', 1)
        app.schedule_warmup()
        if args.smoke_test:
            app.start_smoke_test(args.smoke_test, screenshots=not args.smoke_no_screenshots)
        if args.smoke_dispersion:
            from tools.smoke_dispersion import start_gui_smoke
            root.after(350, start_gui_smoke, app, args.smoke_dispersion)
        root.mainloop()
        return 0
    except Exception as e:
        if args.run or args.monte_carlo is not None or args.calibrate or args.leave_one_out:
            if sys.stderr:
                print(f'计算失败：{e}', file=sys.stderr)
            return 1
        import tkinter.messagebox as mb
        mb.showerror('启动失败', str(e))
        return 1


if __name__ == '__main__':
    from multiprocessing import freeze_support
    freeze_support()
    raise SystemExit(main())
