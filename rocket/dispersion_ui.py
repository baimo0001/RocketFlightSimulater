"""Monte Carlo configuration, run coordination, and result views."""

from copy import deepcopy
import csv
import io
import json
from pathlib import Path
import queue
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .project import ProjectError
from . import ui_style as ui


RUN_FIELDS = (
    ('trials', '试验次数', int),
    ('seed', '随机种子', int),
    ('workers', '进程数（0 为自动）', int),
    ('wind_speed_mean_m_s', '风速均值（m/s）', float),
    ('wind_speed_std_m_s', '风速标准差（m/s）', float),
    ('wind_direction_mean_deg', '来向均值（°）', float),
    ('wind_direction_std_deg', '来向标准差（°）', float),
)
UNCERTAINTY_FIELDS = (
    ('thrust_error_pct', '推力偏差（±%）', float),
    ('mass_error_pct', '质量偏差（±%）', float),
    ('density_error_pct', '空气密度偏差（±%）', float),
    ('cd_std_fraction','已标定 k 的相对标准差',float),
    ('rail_tilt_deg', '名义导轨倾角（°）', float),
    ('rail_azimuth_deg', '名义导轨方位（°）', float),
    ('rail_error_deg', '导轨每轴偏差（±°）', float),
)
LOCATION_FIELDS = (
    ('latitude_deg', '发射点纬度（°）', float),
    ('longitude_deg', '发射点经度（°）', float),
)
ADVANCED_FIELDS=(('attitude_mode','散布姿态档位（A / B）',str),
    ('convergence_window','收敛观察窗口 / 次',int),('convergence_min_trials','最少有效收敛样本',int),
    ('convergence_check_every','收敛检查间隔 / 次',int),('convergence_tolerance','面积相对变化 / 有效比例变化上限',float))
CONFIG_FIELDS = RUN_FIELDS + UNCERTAINTY_FIELDS + LOCATION_FIELDS + ADVANCED_FIELDS
PARAMETER_LABELS=dict(density_factor='空气密度倍率',rail_east_error_deg='东向导轨偏差（度）',rail_north_error_deg='北向导轨偏差（度）',wind_speed_m_s='测风风速（m/s）',wind_direction_deg='风来向（度）',
    wind_shear_exponent='风切指数',gust_fraction='阵风强度比例',temperature_offset_k='温度偏差（K）',
    rail_tilt_deg='导轨倾角（度）',rail_azimuth_deg='导轨方位（度）',thrust_factor='总冲倍率',
    mass_factor='质量倍率',cg_shift_m='重心偏移（m）',cd_factor='已标定 k 的倍率',
    deployment_delay_offset_s='开伞延时偏差（s）',parachute_factor='降落伞 CdA 倍率',
    thrust_tilt_east_deg='局部东向推力偏角（度）',thrust_tilt_north_deg='局部北向推力偏角（度）')
ZONE_COLUMNS = ('name', 'east_m', 'north_m', 'radius_m')
PLOT_TABS = (
    ('dispersion_scatter', '落点图'),
    ('dispersion_deployment', '开伞高度'),
    ('dispersion_sensitivity', '敏感性'),
)
MODEL_NOTE = ('共享三维平动与箭轴姿态内核，包含风廓线、OU 阵风和渐进双伞；不含地形、滚转、科氏力和多级。')


def _coordinate_run(project, config, cancel, messages):
    # This entry point owns pure data. Tk resources can be released even while
    # the coordinator is waiting for child processes to acknowledge cancellation.
    try:
        from .dispersion import run_dispersion

        def progress(completed, requested):
            messages.put(('progress', (completed, requested)))

        result = run_dispersion(project, config, cancel=cancel, progress=progress)
    except Exception as error:
        messages.put(('error', str(error)))
    else:
        messages.put(('result', result))


def _number(value, digits=2, suffix=''):
    return '—' if value is None else f'{value:.{digits}f}{suffix}'


def _percent(value):
    return '—' if value is None else f'{value:.1%}'


from .error_warnings import EXPERIMENTAL_NOTICE


def _summary(result):
    from .validity import dispersion_lines
    from .dispersion_stats import summarize_trials
    config = result['config']
    stats = result['summary'] if 'low_risk' in result['summary'] else summarize_trials(result['trials'],config)
    counts = stats['counts']
    lines = [
        f"项目快照 · {result['project']['name']}",
        f"试验时间 {result['created_at']}  ·  耗时 {result['elapsed_s']:.2f} s  ·  "
        f"进程数 {result['workers']}",
        MODEL_NOTE,
        ('A 档落点不可靠，仅供快速预估。' if config.get('attitude_mode')=='A' else '')+EXPERIMENTAL_NOTICE,
        '',
        '试验结果',
        f"{'已取消' if result['cancelled'] else '面积已收敛' if result.get('converged') else '已完成'}  ·  "
        f"请求 {result['requested']}  ·  完成 {result['completed']}  ·  "
        f"未完成 {result['requested'] - result['completed']}",
        f"有效落地 {counts['valid_landings']}  ·  数值失败 {counts['failed']}  ·  "
        f"未落地 {counts['non_landed']}  ·  超出有效模型 {counts['invalid_model']}",
        f"有效落地试验中未开伞 {counts['no_deployment']}",
        '',
        '有效样本落点统计（条件统计）',
    ]
    if center := stats['center']:
        lines.append(f"质心  东 {center['east_m']:.2f} m  ·  北 {center['north_m']:.2f} m")
    lines.append(f"最大落点距离 {_number(stats['max_distance_m'], suffix=' m')}  ·  "
                 f"95% 落点半径 {_number(stats['radius95_m'], suffix=' m')}")
    if ellipse := stats['ellipse']:
        lines.extend([
            f"95% 样本覆盖椭圆  ·  半长轴 {ellipse['semi_major_m']:.2f} m  ·  "
            f"半短轴 {ellipse['semi_minor_m']:.2f} m",
            f"东向逆时针角度 {ellipse['angle_deg']:.2f}°  ·  "
            f"实际样本覆盖率 {_percent(ellipse['coverage'])}  ·  秩 {ellipse['rank']}",
            '椭圆用于观察本次有效样本的覆盖范围。均值置信区间和实际安全边界需另行评估。',
        ])
    lines.extend(['', '开伞高度'])
    if deployment := stats['deployment']:
        lines.extend([
            f"开伞且有效落地 {deployment['count']}  ·  平均 {deployment['mean_m']:.2f} m  ·  "
            f"标准差 {deployment['std_m']:.2f} m",
            f"第 5 / 50 / 95 百分位  {deployment['p05_m']:.2f} / "
            f"{deployment['p50_m']:.2f} / {deployment['p95_m']:.2f} m",
            f"最小 {deployment['min_m']:.2f} m  ·  最大 {deployment['max_m']:.2f} m",
        ])
    else:
        lines.append('没有开伞且有效落地的试验。')
    rates=stats.get('model_notice_rates')
    if rates and any(rates[0][k]['assessed'] for k in ('profile_height','profile_position','damping_height','damping_position')):
        from .notice_rates import CHANNELS, display
        lines.extend(['','模型敏感度提示出现率（分母为该项已评估数）'])
        lines.extend(f"{label}  {display(rates[0][k])}" for k,label in CHANNELS.items())
        lines.extend(f"离轨攻角 {r['band']}  任一提示 {display(r['any'])}" for r in rates[1:])
    else:
        lines.extend(['', '模型敏感度提示出现率未评估'])
    lines.extend(['', '风险区命中率（分母为有效落地试验数）'])
    if not stats['risks']:
        lines.append('本次试验未设置风险区。')
    for zone in stats['risks']:
        lines.append(f"{zone['name']}  ·  {zone['hits']}/{zone['total']}  ·  "
                     f"{_percent(zone['fraction'])}  ·  95% 区间 "
                     f"{_percent(zone['ci95_low'])} 至 {_percent(zone['ci95_high'])}")
    lines.extend(['', '敏感性（Spearman 秩相关，表示统计关联）'])
    if not stats['sensitivity']:
        lines.append('没有可报告的相关系数。')
    for entry in stats['sensitivity']:
        lines.append(f"{entry['label']}  ·  东 {_number(entry['east_rho'], 3)}  ·  "
                     f"北 {_number(entry['north_rho'], 3)}  ·  "
                     f"距离 {_number(entry['distance_rho'], 3)}")
    lines.extend(['', '试验配置快照'])
    for key, label, _ in CONFIG_FIELDS:
        value = config[key]
        lines.append(f"{label}  {'未设置' if value is None else value}")
    for zone in config['risk_zones']:
        lines.append(f"{zone['name']}  ·  东 {zone['east_m']} m  ·  北 {zone['north_m']} m  ·  "
                     f"半径 {zone['radius_m']} m")
    if stats.get('validity'):
        lines[0:0]=dispersion_lines(stats['validity'])+['']
    full, selection = stats['all_landings'], stats['selection']
    scope=[f"有效样本比例 {_percent(selection['valid_fraction_completed'])}  ·  "
           f"{counts['valid_landings']}/{counts['completed']} 次已完成",
           f"有效 / 全部数值落点 {counts['valid_landings']}/{full['count']}  ·  "
           f"{_percent(selection['valid_fraction_landed'])}",
           f"有效样本95%椭圆覆盖全部数值落点 {_percent(selection['valid_ellipse_coverage_all_landings'])}",
           '筛选可能删去漂移较大的轨迹；有效椭圆只描述筛选后的样本。',
           '', '全部数值落点范围（含越界诊断点）']
    layers=stats['layers']
    risk=layers['error_risk']
    cal=layers['calibration']
    scope[:0]=[f"数值落地 {layers['numerical']}  ·  适用范围内 {layers['in_scope']}",
               f"模型敏感度  低 {risk['low']} / 高 {risk['high']} / 未评估 {risk['unassessed']}",
               f"标定范围  内 {cal['inside']} / 外 {cal['outside']} / 未评估 {cal['unassessed']}"]
    if e:=stats['low_risk']['ellipse']:
        scope.append(f"低敏感度子集椭圆  ·  半长轴 {e['semi_major_m']:.2f} m  ·  半短轴 {e['semi_minor_m']:.2f} m")
    else:scope.append('没有可用于低敏感度子集椭圆的落点。')
    if bounds := full['bounds']:
        scope += [f"东向 {bounds['east_min_m']:.2f} 至 {bounds['east_max_m']:.2f} m  ·  "
                  f"北向 {bounds['north_min_m']:.2f} 至 {bounds['north_max_m']:.2f} m",
                  f"最远 {_number(full['max_distance_m'])} m  ·  95%半径 {_number(full['radius95_m'])} m",
                  f"全部数值落点95%椭圆  ·  半长轴 {full['ellipse']['semi_major_m']:.2f} m  ·  "
                  f"半短轴 {full['ellipse']['semi_minor_m']:.2f} m"]
    else: scope += ['没有取得数值落点，不能给出范围。']
    scope += ['失败、未落地及未完成试验不在范围内；越界点的位置仍有模型不确定性。']
    for zone in full['risks']:
        scope.append(f"全部数值落点命中 · {zone['name']}  ·  {zone['hits']}/{zone['total']}  ·  {_percent(zone['fraction'])}")
    lines[0:0]=scope+['']
    return '\n'.join(lines)


class DispersionWindow:
    def __init__(self, app):
        from .dispersion import default_config

        self.app = app
        self.window = tk.Toplevel(app.root)
        self.window.title('蒙特卡洛落点散布')
        self.window.configure(background=ui.BG)
        self.window.protocol('WM_DELETE_WINDOW', self.close)
        screen_width = self.window.winfo_screenwidth()
        screen_height = self.window.winfo_screenheight()
        dpi_scale = self.window.winfo_fpixels('1i') / 96
        width = min(round(950 * dpi_scale), screen_width - 64)
        height = min(round(710 * dpi_scale), screen_height - 100)
        self.window.geometry(f'{width}x{height}+48+48')
        self.window.minsize(min(round(560 * dpi_scale), width),
                            min(round(420 * dpi_scale), height))
        self.closed = False
        self.result = None
        self.cancel_event = self.poll_job = self.export_future = None
        self.messages = queue.SimpleQueue()
        self.variables = {key: tk.StringVar(self.window) for key, _, _ in CONFIG_FIELDS}
        self.loading_config=False
        self.config_dirty=False
        self.form_scrollers = {}
        self.plots = {}
        self._layout()
        from .dispersion import project_config
        self._set_config(project_config(app.project))
        for variable in [*self.variables.values(),self.auto_stop,self.damping_uncertainty,self.compare_models]:
            variable.trace_add('write',self._config_changed)
        for widget in (self.risk_text,self.parameters_text):
            widget.edit_modified(False)
            widget.bind('<<Modified>>',self._text_config_changed)

    def _config_changed(self,*args):
        if self.loading_config or self.closed:return
        self.config_dirty=True;self.app.dirty=True
        try:self.app.project['montecarlo']=deepcopy(self.get_config(persist=False))
        except ProjectError:pass
        self.app._update_title()

    def _text_config_changed(self,event):
        if self.closed:return
        if event.widget.edit_modified():
            event.widget.edit_modified(False)
            self._config_changed()

    def lift(self):
        self.window.deiconify()
        self.window.lift()
        self.window.focus_set()

    def _layout(self):
        host = ttk.Frame(self.window, style='Shell.TFrame', padding=(12, 9))
        host.pack(expand=True, fill='both')
        actions = ttk.Frame(host, style='Shell.TFrame')
        actions.pack(fill='x', pady=(0, 7))
        self.run_button = ttk.Button(actions, text='运行散布', command=self.run, style='Primary.TButton')
        self.run_button.pack(side='left', padx=(0, 6))
        self.cancel_button = ttk.Button(actions, text='取消', command=self.cancel, state='disabled')
        self.cancel_button.pack(side='left')
        self.export_button = ttk.Button(actions, text='导出散布报告', command=self.export, state='disabled')
        self.export_button.pack(side='right')
        feedback = ttk.Frame(host, style='Shell.TFrame')
        feedback.pack(side='bottom', fill='x', pady=(6, 0))
        self.status = tk.StringVar(self.window, value='待运行')
        feedback_label = ttk.Label(feedback, textvariable=self.status, style='Shell.TLabel',
                                   wraplength=480)
        feedback_label.pack(fill='x', pady=(0, 4))
        feedback.bind('<Configure>', lambda event: feedback_label.configure(wraplength=max(1, event.width)))
        self.progress = ttk.Progressbar(feedback, mode='determinate')
        self.progress.pack(fill='x')
        self.tabs = ttk.Notebook(host)
        self.tabs.pack(expand=True, fill='both')
        self.tabs.enable_traversal()
        self.settings_page = ttk.Frame(self.tabs, padding=9)
        self.results_page = ttk.Frame(self.tabs, padding=9)
        self.tabs.add(self.settings_page, text='试验设置')
        self.tabs.add(self.results_page, text='试验结果')
        self._settings()
        self._results()
        self.tabs.bind('<<NotebookTabChanged>>', self._show_plot)
        self.window.bind('<MouseWheel>', self._scroll_form)
        self.window.bind('<Button-4>', self._scroll_form)
        self.window.bind('<Button-5>', self._scroll_form)

    def _settings(self):
        files = ttk.Frame(self.settings_page)
        files.pack(fill='x', pady=(0, 7))
        ttk.Button(files, text='载入配置', command=self.load_config).pack(side='left', padx=(0, 6))
        ttk.Button(files, text='保存配置', command=self.save_config).pack(side='left')
        tabs = ttk.Notebook(self.settings_page)
        tabs.pack(expand=True, fill='both')
        tabs.enable_traversal()
        for title, fields, note in (
                ('试验与风场', RUN_FIELDS,
                 '风向为风吹来的方向，0° 表示北风，90° 表示东风。'
                 '风速采用非负截断正态分布，风向采用环绕正态分布。'),
                ('不确定性', UNCERTAINTY_FIELDS,
                 '偏差在 ±给定值内均匀抽样。导轨名义方位从北向东顺时针计角。')):
            frame = ttk.Frame(tabs)
            tabs.add(frame, text=title)
            form = self._scrollable_form(frame)
            self._form_fields(form, fields)
            self._note(form, note).grid(row=2*len(fields), column=0, columnspan=2, sticky='ew', pady=(8, 0))
        location = ttk.Frame(tabs, padding=10)
        tabs.add(location, text='坐标与风险区')
        coordinates = ttk.Frame(location)
        coordinates.pack(fill='x')
        self._form_fields(coordinates, LOCATION_FIELDS)
        self._note(location, '经纬度可同时留空。填写后导出地理坐标文件与地图。').pack(fill='x', pady=(5, 9))
        self._note(location, '风险区可留空。每行填写名称, 东偏移(m), 北偏移(m), 半径(m)。'
                   '名称中含逗号时使用英文双引号。').pack(fill='x', pady=(0, 5))
        self.risk_text = self._text_panel(location, height=5)
        parameters=ttk.Frame(tabs,padding=10);tabs.add(parameters,text='完整参数表')
        buttons=ttk.Frame(parameters);buttons.pack(fill='x')
        for label,name in [('标准预设','standard'),('实测后预设','measured'),('零不确定度','zero')]:
            ttk.Button(buttons,text=label,command=lambda value=name:self._load_parameter_preset(value)).pack(side='left',padx=(0,5))
        ttk.Button(buttons,text='查看合并后的完整表',command=self._show_effective).pack(side='left')
        self._note(parameters,'每行：参数, 分布（正态/均匀）, 均值, 标准差, 下界, 上界；无界留空。'
            '只覆盖列出的参数，其他变量继承基础设置。固定变量需显式填 0 标准差。'
            'k 使用相对已标定值的倍率，标准差应采用标定不确定度。').pack(fill='x',pady=6)
        self.parameters_text=self._text_panel(parameters,height=15)
        convergence=ttk.Frame(tabs);tabs.add(convergence,text='姿态与收敛')
        form=self._scrollable_form(convergence);self._form_fields(form,ADVANCED_FIELDS)
        self.auto_stop=tk.BooleanVar(self.window,value=True)
        ttk.Checkbutton(form,text='两组95%椭圆面积及有效比例稳定后停止',variable=self.auto_stop).grid(row=100,column=0,columnspan=2,sticky='w')

        self.damping_uncertainty=tk.BooleanVar(self.window,value=False)
        ttk.Checkbutton(form,text='B 档气动阻尼各按 50% 抽样（线性 / 参考）',
                        variable=self.damping_uncertainty).grid(row=101,column=0,columnspan=2,sticky='w')

        self.compare_models=tk.BooleanVar(self.window,value=False)
        ttk.Checkbutton(form,text='逐次比较模型敏感度（B 档，增加计算时间）',
                        variable=self.compare_models).grid(row=102,column=0,columnspan=2,sticky='w')

    def _show_effective(self):
        from .dispersion import merged_parameters
        from tkinter import messagebox
        try:
            config=self.get_config(False)
            rows=merged_parameters(config,self.app.get_project(include_montecarlo=False))
        except ProjectError as exc:
            messagebox.showerror('参数无效',str(exc),parent=self.window)
            return
        top=tk.Toplevel(self.window)
        top.title('实际使用的随机参数')
        box=ttk.Treeview(top,columns=('var','dist','mean','std','lo','hi','source'),show='headings',height=len(rows))
        for col,label in zip(box['columns'],['变量','分布','均值','标准差','下限','上限','来源']):
            box.heading(col,text=label)
            box.column(col,width=185 if col=='var' else 94)
        keys={r['name'] for r in config['parameters']}
        for r in rows:
            vals=[PARAMETER_LABELS[r['name']], '均匀' if r['distribution']=='uniform' else '正态']
            vals += ['—' if r[k] is None else f'{r[k]:.7g}' for k in ('mean','sigma','lower','upper')]
            box.insert('','end',values=vals+['覆盖' if r['name'] in keys else '继承'])
        box.pack(fill='both',expand=True)

    def _load_parameter_preset(self,name):
        from .dispersion import parameter_preset
        self._write_parameter_table(parameter_preset(self.app.get_project(include_montecarlo=False),name))
        self._config_changed()

    def _write_parameter_table(self,parameters):
        stream=io.StringIO();writer=csv.writer(stream,lineterminator='\n')
        for row in parameters:
            writer.writerow([PARAMETER_LABELS[row['name']],{'normal':'正态','uniform':'均匀'}[row['distribution']],
                row['mean'],row['sigma'],'' if row['lower'] is None else row['lower'],'' if row['upper'] is None else row['upper']])
        self.parameters_text.delete('1.0','end');self.parameters_text.insert('1.0',stream.getvalue())

    def _form_fields(self, parent, fields):
        for key, label, _ in fields:
            caption=ttk.Label(parent, text=label)
            entry = ttk.Entry(parent, textvariable=self.variables[key], width=16)
            ui.form_row(parent,caption,entry)
            if parent.master in self.form_scrollers:
                entry.bind('<FocusIn>', self._reveal_field)

    def _note(self, parent, text):
        label = ttk.Label(parent, text=text, style='Subtitle.TLabel', wraplength=380)
        label.bind('<Configure>', lambda event: label.configure(wraplength=max(1, event.width)))
        return label

    def _scrollable_form(self, parent):
        canvas = tk.Canvas(parent, background=ui.PANEL, highlightthickness=0, yscrollincrement=12)
        scrollbar = ttk.Scrollbar(parent, command=canvas.yview)
        scrollbar.pack(side='right', fill='y')
        canvas.pack(side='left', expand=True, fill='both')
        canvas.configure(yscrollcommand=scrollbar.set)
        content = ttk.Frame(canvas, padding=10)
        item = canvas.create_window(0, 0, anchor='nw', window=content)
        canvas.bind('<Configure>', lambda event: canvas.itemconfigure(item, width=event.width))
        content.bind('<Configure>', lambda event: canvas.configure(scrollregion=canvas.bbox(item)))
        self.form_scrollers[canvas] = content
        return content

    def _scroll_form(self, event):
        for canvas, content in self.form_scrollers.items():
            if event.widget in (canvas, content) or event.widget.master is content:
                step = 1 if getattr(event, 'num', None) == 4 else -1
                if event.delta:
                    step = int(event.delta) if sys.platform == 'darwin' else int(event.delta / 120)
                canvas.yview_scroll(-step, 'units')
                return 'break'

    def _reveal_field(self, event):
        field = event.widget
        form = field.master
        canvas = form.master
        top = field.winfo_y()
        bottom = top + field.winfo_height()
        current = canvas.canvasy(0)
        height = canvas.winfo_height()
        if top < current:
            canvas.yview_moveto(top / form.winfo_height())
        elif bottom > current + height:
            canvas.yview_moveto((bottom - height + 12) / form.winfo_height())

    def _text_panel(self, parent, *, height):
        frame = ttk.Frame(parent)
        frame.pack(expand=True, fill='both')
        text = tk.Text(frame, wrap='word', width=32, height=height, background=ui.INPUT,
                       foreground=ui.TEXT, insertbackground=ui.TEXT, selectbackground=ui.SELECTED,
                       relief='flat', padx=8, pady=6)
        scrollbar = ttk.Scrollbar(frame, command=text.yview)
        scrollbar.pack(side='right', fill='y')
        text.configure(yscrollcommand=scrollbar.set)
        text.pack(side='left', expand=True, fill='both')
        return text

    def _results(self):
        self.snapshot_label = ttk.Label(self.results_page, text='尚无试验快照',
                                        style='PanelTitle.TLabel')
        self.snapshot_label.pack(fill='x', pady=(0, 6))
        self.result_tabs = ttk.Notebook(self.results_page)
        self.result_tabs.pack(expand=True, fill='both')
        self.result_tabs.enable_traversal()
        self.result_tabs.bind('<<NotebookTabChanged>>', self._show_plot)
        overview = ttk.Frame(self.result_tabs, padding=(0, 3))
        self.result_tabs.add(overview, text='概览')
        self.summary_text = self._text_panel(overview, height=10)
        self._set_summary('运行散布后显示项目快照、试验结果和统计。\n\n' + MODEL_NOTE)
        self.plot_frames = {}
        for kind, title in PLOT_TABS:
            frame = ttk.Frame(self.result_tabs)
            self.result_tabs.add(frame, text=title)
            ttk.Label(frame, text='运行散布后显示图表。', style='Subtitle.TLabel').pack(pady=12)
            self.plot_frames[kind] = frame

    def get_config(self,persist=True):
        from .dispersion import validate_config

        config = {}
        for key, label, convert in CONFIG_FIELDS:
            raw = self.variables[key].get().strip()
            try:
                config[key] = None if not raw and key in ('latitude_deg', 'longitude_deg') else convert(raw)
            except ValueError as error:
                expected = '整数' if convert is int else '数值'
                raise ProjectError(f'{label}：请输入有效{expected}') from error
        source = self.risk_text.get('1.0', 'end-1c')
        zones = csv.reader(io.StringIO(source), skipinitialspace=True, strict=True)
        config['risk_zones'] = []
        try:
            for row in zones:
                if not row or (len(row) == 1 and not row[0].strip()):
                    continue
                name, east, north, radius = row
                values = (name, float(east), float(north), float(radius))
                config['risk_zones'].append(dict(zip(ZONE_COLUMNS, values)))
        except (ValueError, csv.Error) as error:
            raise ProjectError(f'风险区第 {zones.line_num} 行需要名称、东偏移、北偏移和半径') from error
        config['parameters']=[];config['auto_stop']=self.auto_stop.get()
        config['damping_uncertainty']=self.damping_uncertainty.get()
        config['compare_models']=self.compare_models.get()
        try:
            names={value:key for key,value in PARAMETER_LABELS.items()}
            for row in csv.reader(io.StringIO(self.parameters_text.get('1.0','end-1c')),skipinitialspace=True):
                if not row or len(row)==1 and not row[0].strip():continue
                key,distribution,mean,sigma,lower,upper=[value.strip() for value in row]
                config['parameters'].append(dict(name=names.get(key,key),
                    distribution={'正态':'normal','均匀':'uniform'}.get(distribution,distribution),
                    mean=float(mean),sigma=float(sigma),lower=float(lower) if lower else None,upper=float(upper) if upper else None))
        except (ValueError,csv.Error) as error:raise ProjectError('完整参数表需要六列，均值、标准差和边界使用数值') from error
        result=validate_config(config)
        return result

    def _set_config(self, config):
        self.loading_config=True
        for key, variable in self.variables.items():
            value = config[key]
            variable.set('' if value is None else str(value))
        text = io.StringIO(newline='')
        writer = csv.writer(text, lineterminator='\n', quoting=csv.QUOTE_NONNUMERIC)
        for zone in config['risk_zones']:
            writer.writerow([zone[key] for key in ZONE_COLUMNS])
        self.risk_text.delete('1.0', 'end')
        self.risk_text.insert('1.0', text.getvalue())
        self._write_parameter_table(config['parameters']);self.auto_stop.set(config['auto_stop'])
        self.damping_uncertainty.set(config.get('damping_uncertainty',False))
        self.compare_models.set(config.get('compare_models',False))
        self.risk_text.edit_modified(False);self.parameters_text.edit_modified(False)
        self.loading_config=False;self.config_dirty=False

    def load_config(self):
        from .dispersion import validate_config

        name = filedialog.askopenfilename(parent=self.window, title='载入散布配置',
                                          filetypes=[('JSON 配置', '*.json')])
        if not name:
            return
        try:
            data = json.loads(Path(name).read_text(encoding='utf-8-sig'))
            if not isinstance(data, dict):
                raise ProjectError('散布配置必须为 JSON 对象')
            self._set_config(validate_config(data))
            self._config_changed()
        except (ValueError, OSError) as error:
            messagebox.showerror('配置载入失败', str(error), parent=self.window)

    def save_config(self):
        try:
            config = self.get_config()
            name = filedialog.asksaveasfilename(parent=self.window, title='保存散布配置',
                                                defaultextension='.json',
                                                filetypes=[('JSON 配置', '*.json')])
            if name:
                Path(name).write_text(json.dumps(config, ensure_ascii=False, indent=2, allow_nan=False)
                                      + '\n', encoding='utf-8')
        except (ValueError, OSError) as error:
            messagebox.showerror('配置保存失败', str(error), parent=self.window)

    def run(self):
        if self.closed or self.cancel_event is not None or self.export_future is not None:
            return
        try:
            config = self.get_config()
            project = deepcopy(self.app.get_project())
        except ProjectError as error:
            messagebox.showerror('无法开始散布试验', str(error), parent=self.window)
            return
        self.cancel_event = threading.Event()
        self.progress.configure(maximum=config['trials'], value=0)
        self.status.set(f"正在计算 0 / {config['trials']}")
        self._update_buttons()
        threading.Thread(target=_coordinate_run, name='dispersion-coordinator',
                         args=(project, config, self.cancel_event, self.messages)).start()
        self._schedule_poll()

    def cancel(self):
        if self.cancel_event is not None:
            self.cancel_event.set()
            self.cancel_button.state(['disabled'])
            self.status.set('正在取消，保留已完成的试验…')

    def export(self):
        if self.closed or self.result is None or self.cancel_event is not None or self.export_future is not None:
            return
        directory = filedialog.askdirectory(parent=self.window, title='选择散布报告导出目录')
        if not directory:
            return
        from .dispersion_report import export_dispersion

        self.export_future = self.app.render_executor.submit(export_dispersion, self.result, Path(directory))
        self.status.set('正在导出试验快照…')
        self._update_buttons()
        self._schedule_poll()

    def _update_buttons(self):
        busy = self.cancel_event is not None or self.export_future is not None
        self.run_button.state(['disabled' if busy else '!disabled'])
        self.cancel_button.state(['!disabled' if self.cancel_event is not None else 'disabled'])
        self.export_button.state(['disabled' if busy or self.result is None else '!disabled'])

    def _schedule_poll(self):
        if self.poll_job is None and (self.cancel_event is not None or self.export_future is not None):
            self.poll_job = self.window.after(35, self._poll)

    def _poll(self):
        self.poll_job = None
        last_progress = None
        while True:
            try:
                kind, payload = self.messages.get_nowait()
            except queue.Empty:
                break
            if kind == 'progress':
                last_progress = payload
                continue
            self.cancel_event = None
            last_progress = None
            if kind == 'result':
                self._apply_result(payload)
            else:
                self.status.set('散布试验失败')
                messagebox.showerror('散布试验失败', payload, parent=self.window)
            if self.closed:
                return
            self._update_buttons()
        if last_progress is not None:
            completed, requested = last_progress
            self.progress.configure(maximum=requested, value=completed)
            if not self.cancel_event.is_set():
                self.status.set(f'正在计算 {completed} / {requested}')
        if self.export_future is not None and self.export_future.done():
            future, self.export_future = self.export_future, None
            self._update_buttons()
            try:
                path = future.result()
            except Exception as error:
                self.status.set('散布报告导出失败')
                messagebox.showerror('散布报告导出失败', str(error), parent=self.window)
            else:
                self.status.set(f'报告已导出 · {path}')
        self._schedule_poll()

    def _set_summary(self, text):
        self.summary_text.configure(state='normal')
        self.summary_text.delete('1.0', 'end')
        self.summary_text.insert('1.0', text)
        self.summary_text.configure(state='disabled')

    def _apply_result(self, result):
        for frame in self.plot_frames.values():
            for widget in frame.winfo_children():
                widget.destroy()
        self.plots.clear()
        self.result = result
        project_name = ' '.join(result['project']['name'].splitlines())
        self.snapshot_label.configure(text=f"种子 {result['config']['seed']}  ·  项目快照 {project_name}")
        self._set_summary(_summary(result))
        self.progress.configure(maximum=result['requested'], value=result['completed'])
        state = '已取消' if result['cancelled'] else '已完成'
        self.status.set(f"{state} · {result['completed']} / {result['requested']}")
        self.tabs.select(self.results_page)
        self.result_tabs.select(0)

    def _show_plot(self, event):
        if (self.closed or self.result is None or self.tabs.select() != str(self.results_page)):
            return
        selected = self.result_tabs.select()
        for kind, parent in self.plot_frames.items():
            if str(parent) != selected or kind in self.plots:
                continue
            from .plot_view import ChineseToolbar, PlotCanvas

            canvas = PlotCanvas(self.result, kind, parent, self.app.render_executor)
            toolbar = ChineseToolbar(canvas, parent, pack_toolbar=False)
            toolbar.pack(side='bottom', fill='x')
            canvas.get_tk_widget().pack(expand=True, fill='both')
            self.plots[kind] = canvas
            break

    def close(self):
        if self.closed:
            return
        self.closed = True
        if self.cancel_event is not None:
            self.cancel_event.set()
            self.cancel_event = None
        if self.poll_job is not None:
            self.window.after_cancel(self.poll_job)
            self.poll_job = None
        if self.app.dispersion_window is self:
            self.app.dispersion_window = None
        self.window.destroy()
        self.variables.clear()
        self.plots.clear()
        self.plot_frames.clear()
        self.form_scrollers.clear()
        self.status = self.window = self.app = None
        self.run_button = self.cancel_button = self.export_button = self.progress = None
        self.summary_text = self.risk_text = self.snapshot_label = self.settings_page = self.results_page = None
        self.parameters_text=self.auto_stop=self.damping_uncertainty=self.compare_models=None
        self.tabs = self.result_tabs = None
        self.export_future = self.result = None
