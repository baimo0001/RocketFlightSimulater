import argparse
import json
import sys
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description='模型火箭设计与仿真 APP')
    parser.add_argument('--project', type=Path, help='载入 JSON 项目')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--run', action='store_true', help='无界面竖直飞行计算')
    mode.add_argument('--monte-carlo', type=int, metavar='N', help='无界面落点散布仿真次数')
    parser.add_argument('--seed', type=int, help='蒙特卡洛随机种子')
    parser.add_argument('--workers', type=int, help='并行进程数，0为自动')
    parser.add_argument('--mc-config', type=Path, help='落点散布设置 JSON 或先前的 result.json')
    parser.add_argument('--export', type=Path, help='报告输出目录（与 --run 或 --monte-carlo 配合）')
    parser.add_argument('--demo', action='store_true', help='使用演示项目')
    parser.add_argument('--smoke-test', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--smoke-no-screenshots', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--smoke-dispersion', type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    from rocket.project import default_project, load_project, ProjectError
    try:
        p = load_project(args.project) if args.project else default_project()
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
        app.backend_job = root.after(150, app.warm_plot_backend)
        if args.smoke_test:
            app.start_smoke_test(args.smoke_test, screenshots=not args.smoke_no_screenshots)
        if args.smoke_dispersion:
            from tools.smoke_dispersion import start_gui_smoke
            root.after(350, start_gui_smoke, app, args.smoke_dispersion)
        root.mainloop()
        return 0
    except Exception as e:
        if args.run or args.monte_carlo is not None:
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
