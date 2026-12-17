from concurrent.futures import ThreadPoolExecutor
import copy
import json
import logging
import math
import queue
import sys
import threading
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from pathlib import Path
from time import monotonic

from .project import default_project, validate_project, load_project, save_project, ProjectError, without_source_fields
from .report import export_report, summary_text, EVENT_LABELS, STATUS_LABELS
from . import APP_NAME, ui_style as ui
from .geometry import NOSE_SHAPES, nose_radius, body_radius, contraction


log = logging.getLogger(__name__)


COMPONENTS = {
    'nose': ('头锥', '箭体', 'body.nose_length_m'),
    'tube': ('箭身管', '箭体', 'body.diameter_m'),
    'transition': ('圆台收缩段', '箭体', 'body.transition_length_m'),
    'fins': ('梯形尾翼', '箭体', 'body.fin_root_m'),
    'mass': ('质量部件', '箭体', None),
    'recovery': ('降落伞', '发射', None),
    'motor': ('发动机', '发动机', None),
    'structure': ('壳体与连接件', '结构', None),
}


def get_value(data, path):
    for key in path.split('.'):
        data = data[key]
    return data


def put_value(data, path, value):
    keys = path.split('.')
    for key in keys[:-1]:
        data = data[key]
    data[keys[-1]] = value


def _analyze_preview(project):
    from .analysis import analyze
    from .motor import build_motor

    try:
        return analyze(project, build_motor(project))
    except (ValueError, ArithmeticError):
        return None


def _plot_widgets():
    from .plot_view import ChineseToolbar, PlotCanvas

    return ChineseToolbar, PlotCanvas


def _warm_drawing():
    # Run on the single rendering thread. Tk widgets stay on the main thread.
    try:
        _plot_widgets()
        from matplotlib.backends.backend_agg import RendererAgg
        from matplotlib.font_manager import FontProperties
        from .report import _figure_class
        _figure_class()
        renderer = RendererAgg(16, 16, 100)
        for size in (10, 11):
            renderer.get_text_width_height_descent('0123456789.0', FontProperties(size=size), False)
    except Exception:
        log.debug('Plot warmup skipped', exc_info=True)


class App:
    def __init__(self, root, project=None):
        self.root = root
        self.project = copy.deepcopy(without_source_fields(project or default_project()))
        self.result = None
        self.stale = True
        self.dirty = False
        self.closed = False
        self.dispersion_window = None
        self.calibration_window = None
        self.analysis_windows = []
        self.loading = False
        self.busy = False
        self.workers = self.curve_future = self.flight_future = None
        self.result_signal = None
        self.curve_preview = self.compare_future = self.compare_job = self.compare_stop = None
        self.revision = 0
        self.variables, self.fields, self.pages = {}, {}, {}
        self.icons = {}
        self.canvases = []
        self.scrollers = {}
        self.render_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='plot')
        self.preview_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='preview')
        self.preview_future = self.preview_project = self.preview_analysis = None
        self.export_future = None
        self.poll_id = self.preview_job = self.repaint_job = self.schematic_job = None
        self.focus_job = self.backend_job = None
        self.window_size = None
        self.resize_bindtag = None
        self.resize_callback = None
        self.layout_job = None
        self.plot_job = None
        self.motor_preload_job = None
        self.split_workspace = None
        self.motor_split_ready = self.results_split_ready = False
        self.active_component = None
        self.messages = queue.Queue()
        self.cancel = threading.Event()
        self.filepath = None
        self.smoke_path = None
        root.tk.call('tk', 'appname', APP_NAME)
        root.title(APP_NAME)
        screen_width, screen_height = root.winfo_screenwidth(), root.winfo_screenheight()
        width, height = min(1450, screen_width-60), min(920, screen_height-90)
        root.geometry(f'{width}x{height}+30+30')
        root.minsize(min(1000, width), min(650, height))
        self.font = ui.configure_theme(root)
        self._layout()
        self._overview_page()
        self._motor_page()
        self._body_page()
        self._structure_page()
        self._launch_page()
        self._results_page()
        self.load_into_form(self.project)
        self.show_page('概览')
        if sys.platform == 'win32':
            # Toplevel widget bindings also run for every descendant. A tag
            # carried only by this window avoids hundreds of Python callbacks
            # while Tk lays out child fields during resizing and tab changes.
            self.resize_bindtag = f'NebulaResize{id(self)}'
            self.resize_callback = root.bind_class(self.resize_bindtag, '<Configure>', self._window_resized)
            root.bindtags((self.resize_bindtag, *root.bindtags()))
        root.protocol('WM_DELETE_WINDOW', self._close)

    def icon(self, name, color=None, points=12):
        color = color or ui.ACCENT
        key = (name, color, points)
        if key not in self.icons:
            self.icons[key] = ui.make_icon(self.root, name, color, points)
        return self.icons[key]

    def tool_button(self, parent, label, command, icon=None, style='Tool.TButton', **options):
        if icon:
            color = '#ffffff' if style == 'Primary.TButton' else ui.ACCENT
            options.update(image=self.icon(icon, color), compound='left')
        return ttk.Button(parent, text=label, command=command, style=style, **options)

    def _layout(self):
        main = ttk.Frame(self.root, style='Shell.TFrame', padding=(12, 8))
        main.pack(expand=True, fill='both')
        self._menus()
        header = ttk.Frame(main, style='Shell.TFrame')
        header.pack(fill='x', pady=(0, 12))
        toolbar = ttk.Frame(main, style='Shell.TFrame')
        toolbar.pack(fill='x', pady=(0, 12))
        self.brand_logo=ui.company_logo(self.root)
        self.root.iconphoto(True,self.brand_logo)
        self.brand_label=ttk.Label(header,image=self.brand_logo,style='Brand.TLabel')
        self.brand_label.pack(side='left',padx=(2,16),pady=2)
        file_actions=ttk.Frame(header,style='Shell.TFrame');file_actions.pack(side='right')
        for label, command, glyph, key in [('新建', self.new_project, 'new', 'n'),
                                            ('打开', self.open_project, 'open', 'o'),
                                            ('保存', self.save, 'save', 's')]:
            self.tool_button(file_actions, label, command, glyph).pack(side='left', padx=(5, 0))
            for variant in (key, key.upper()):
                self.root.bind(f'<Control-{variant}>', lambda event, action=command: action())
                if sys.platform == 'darwin':
                    self.root.bind(f'<Command-{variant}>', lambda event, action=command: action())
        self.tool_button(toolbar, '检查参数', self.check, 'check').pack(side='left')
        self.tool_button(toolbar, '落点散布', self.open_dispersion).pack(side='left', padx=(5, 0))
        self.tool_button(toolbar, '实飞标定', self.open_calibration).pack(side='left', padx=(5, 0))
        self.tool_button(toolbar, '模型说明', self._show_help).pack(side='left', padx=(5, 0))
        self.run_button = self.tool_button(toolbar, '运行仿真', self.run, 'run', 'Primary.TButton')
        self.run_button.pack(side='right')
        self.cancel_button = self.tool_button(toolbar, '取消', self.cancel.set, state='disabled')
        self.export_button = self.tool_button(toolbar, '导出报告', self.export, 'export', state='disabled')
        self.export_button.pack(side='right', padx=(5, 8))
        self.root.bind('<F5>', lambda event: self.run())
        self.status = tk.StringVar(value='加载项目中…')
        footer = ttk.Frame(main, style='Shell.TFrame')
        footer.pack(side='bottom', fill='x', pady=(7, 0))
        self.progress = ttk.Progressbar(footer, mode='indeterminate', length=95)
        ttk.Label(footer, text=APP_NAME, style='Shell.TLabel').pack(side='right', padx=(15, 0))
        ttk.Label(footer, textvariable=self.status, style='Shell.TLabel', wraplength=780).pack(side='left')
        self.workspace=ttk.Panedwindow(main,orient='vertical');self.workspace.pack(fill='both',expand=True)
        self.main_tabs=ttk.Notebook(self.workspace, style='Workspace.TNotebook')
        self.design_tab,self.motor_tab,self.simulation_tab=[ttk.Frame(self.main_tabs,padding=12) for _ in range(3)]
        for frame,label in [(self.design_tab,'火箭设计'),(self.motor_tab,'发动机与配置'),(self.simulation_tab,'飞行仿真')]:
            self.main_tabs.add(frame,text=label)
        self.workspace.add(self.main_tabs,weight=4)
        split=ttk.Panedwindow(self.design_tab,orient='horizontal');split.pack(fill='both',expand=True)
        tree_width = min(330, max(270, int(self.root.winfo_screenwidth() * .20)))
        tree_panel = ttk.Frame(split, width=tree_width, padding=(0,0,10,0))
        tree_panel.pack_propagate(False)
        self.page_host = ttk.Frame(split, padding=(13,0,0,0))
        split.add(tree_panel, weight=0)
        split.add(self.page_host, weight=1)
        tree_header = ttk.Frame(tree_panel)
        tree_header.pack(fill='x', pady=(0, 7))
        ttk.Label(tree_header, text='组件树', style='PanelTitle.TLabel').pack(side='left')
        ttk.Button(tree_header, text='项目属性', style='Tool.TButton', command=self.open_project_properties).pack(side='right')
        actions=ttk.Frame(tree_panel);actions.pack(side='bottom',fill='x',pady=(7,0))
        self.tool_button(actions,'编辑',self._select_component,'edit').pack(side='left',padx=(0,5))
        self.tool_button(actions,'添加质量部件',self.add_mass_part,'add').pack(side='left')
        tree_host=ttk.Frame(tree_panel);tree_host.pack(fill='both',expand=True)
        self.component_tree=ttk.Treeview(tree_host,show='tree',selectmode='browse',height=8)
        tree_bar=ttk.Scrollbar(tree_host,command=self.component_tree.yview)
        tree_bar.pack(side='right',fill='y');self.component_tree.configure(yscrollcommand=tree_bar.set)
        self.component_tree.pack(side='left',fill='both',expand=True)
        self.component_tree.insert('', 'end',iid='rocket',text=' 模型火箭',image=self.icon('project'),open=True)
        self.component_tree.insert('rocket','end',iid='stage',text=' 单级箭体',image=self.icon('stage'),open=True)
        for key, (label, *_details) in COMPONENTS.items():
            self.component_tree.insert('stage','end',iid=key,text=' '+label,image=self.icon(key),open=False)
        self.component_tree.bind('<<TreeviewSelect>>', self._component_selected)
        self.component_tree.bind('<Double-1>', self._select_component)
        self.component_tree.bind('<Return>', self._select_component)
        self.page_host.columnconfigure(0,weight=1);self.page_host.rowconfigure(1,weight=1)
        inspector_header = ttk.Frame(self.page_host)
        inspector_header.grid(row=0,column=0,sticky='ew',pady=(0,7))
        self.page_title=ttk.Label(inspector_header,text='',style='PanelTitle.TLabel')
        self.page_title.pack(side='left')
        self.component_home = ttk.Button(inspector_header, text='组件面板', style='Tool.TButton',
                                         command=lambda: self.show_page('概览'))
        self.inspector_page = None
        for key in ['概览','项目','箭体','结构']:
            self.pages[key] = ttk.Frame(self.page_host)
        self.pages['发动机']=self.motor_tab
        self.sim_tabs=ttk.Notebook(self.simulation_tab);self.sim_tabs.pack(fill='both',expand=True)
        for key,title in [('发射','仿真条件'),('结果','结果与曲线')]:
            frame=ttk.Frame(self.sim_tabs,padding=6);self.sim_tabs.add(frame,text=title);self.pages[key]=frame
        self.preview=ttk.Frame(self.workspace,padding=(9,7));self.workspace.add(self.preview,weight=3)
        viewbar=ttk.Frame(self.preview);viewbar.pack(fill='x',pady=(0,6))
        ttk.Label(viewbar,text='设计预览',style='PanelTitle.TLabel').pack(side='left',padx=(0,12))
        ttk.Label(viewbar,text='侧视图',style='Subtitle.TLabel').pack(side='left',padx=(0,9))
        self.tool_button(viewbar,'适应窗口',self.refresh_preview,'fit').pack(side='left',padx=(0,8))
        self.show_markers=tk.BooleanVar(value=True)
        ttk.Checkbutton(viewbar,text='重心 / 压心',variable=self.show_markers,command=self.draw_schematic).pack(side='left')
        self.overview_text=tk.StringVar(value='等待有效的设计参数')
        overview=ttk.Label(self.preview,textvariable=self.overview_text,style='Subtitle.TLabel',wraplength=1000)
        overview.pack(fill='x',pady=(0,8))
        overview.bind('<Configure>',lambda e:overview.configure(wraplength=max(100,e.width)))
        self.schematic=tk.Canvas(self.preview,height=300,bg=ui.VIEW,highlightthickness=1,highlightbackground=ui.LINE)
        self.schematic.pack(fill='both',expand=True)
        self.schematic.bind('<Configure>', self._queue_schematic)
        self.results_banner=tk.StringVar(value='尚未运行仿真')
        self.main_tabs.bind('<<NotebookTabChanged>>', self._workspace_changed)
        self.main_tabs.bind('<<NotebookTabChanged>>', self._queue_visible_plot, add='+')
        self.sim_tabs.bind('<<NotebookTabChanged>>', self._queue_visible_plot)
        self.workspace.bind('<Configure>', self._workspace_changed)

    def _menus(self):
        bar = tk.Menu(self.root)
        files = tk.Menu(bar, tearoff=False)
        shortcut = '⌘' if sys.platform=='darwin' else 'Ctrl+'
        for label, command, key in [('新建项目',self.new_project,'N'),('打开项目…',self.open_project,'O'),
                                    ('保存项目',self.save,'S')]:
            files.add_command(label=label,command=command,accelerator=shortcut+key)
        files.add_separator();files.add_command(label='导入推力曲线…',command=self.import_motor)
        files.add_command(label='导入OpenRocket项目…',command=self.import_ork)
        files.add_command(label='导出仿真报告…',command=self.export)
        bar.add_cascade(label='文件',menu=files)
        view = tk.Menu(bar,tearoff=False)
        view.add_command(label='火箭设计',command=lambda:self.show_page('概览'))
        view.add_command(label='发动机与推力',command=lambda:self.show_page('发动机'))
        view.add_command(label='飞行结果',command=lambda:self.show_page('结果'))
        size = tk.Menu(view,tearoff=False)
        self.text_scale=tk.DoubleVar(value=1.)
        for scale,label in [(1.,'标准 · 13 磅'),(1.25,'较大 · 16 磅'),(1.5,'大 · 20 磅'),(2.,'特大 · 26 磅')]:
            size.add_radiobutton(label=label,variable=self.text_scale,value=scale,command=self._change_text_scale)
        view.add_separator();view.add_cascade(label='内容字号',menu=size)
        bar.add_cascade(label='查看',menu=view)
        simulation = tk.Menu(bar,tearoff=False)
        for label,command in [('检查参数',self.check),('运行仿真',self.run),('取消计算',self.cancel.set),
                              ('实飞标定…',self.open_calibration),('落点散布…',self.open_dispersion)]:
            simulation.add_command(label=label,command=command)
        bar.add_cascade(label='仿真',menu=simulation)
        simulation.add_separator()
        simulation.add_command(label='场地规则档案…',command=self.edit_site_rules)
        simulation.add_command(label='风速扫描…',command=lambda:self.open_analysis('wind'))
        simulation.add_command(label='ORK一键离线对照…',command=lambda:self.open_analysis('ork'))
        help_menu=tk.Menu(bar,tearoff=False);help_menu.add_command(label='模型说明',command=self._show_help)
        bar.add_cascade(label='帮助',menu=help_menu)
        self.root.configure(menu=bar)

    def _change_text_scale(self):
        ui.set_text_scale(self.root,self.text_scale.get())
        self._queue_schematic()

    def _show_help(self):
        messagebox.showinfo('模型说明',
                            '普通仿真与落点散布共用东北天三维平动和箭轴姿态内核。\n'
                            'A 档快速预估，落点不可靠。B 档五自由度，未建模滚转。\n'
                            '模型假设及公式见应用附带的模型说明。', parent=self.root)

    def open_dispersion(self):
        if self.dispersion_window is None:
            from .dispersion_ui import DispersionWindow

            self.dispersion_window = DispersionWindow(self)
        self.dispersion_window.lift()
        return self.dispersion_window

    def import_ork(self):
        from .launch_tools_ui import open_ork
        open_ork(self)

    def edit_site_rules(self):
        from .launch_tools_ui import edit_site_rules
        return self._guard(lambda:edit_site_rules(self))

    def open_analysis(self, mode):
        from .launch_tools_ui import AnalysisWindow
        window=AnalysisWindow(self,mode)
        self.analysis_windows.append(window)
        return window

    def open_calibration(self):
        if self.calibration_window is None:
            from .calibration_ui import CalibrationWindow
            self.calibration_window=CalibrationWindow(self)
        self.calibration_window.lift()
        return self.calibration_window

    def arrange_panes(self):
        self.layout_job = None
        self._place_workspace_sash(self.main_tabs.select() == str(self.design_tab))
        if not self.motor_split_ready and self.motor_split.winfo_ismapped() and self.motor_split.winfo_width() > 100:
            self.motor_split.sashpos(0, int(self.motor_split.winfo_width() * .49))
            self.motor_split_ready = True
        if not self.results_split_ready and self.results_split.winfo_ismapped() and self.results_split.winfo_width() > 100:
            self.results_split.sashpos(0, min(360, int(self.results_split.winfo_width() * .27)))
            self.results_split_ready = True

    def _place_workspace_sash(self, designing):
        height = self.workspace.winfo_height()
        layout = (designing, height)
        if height > 100 and layout != self.split_workspace:
            self.split_workspace = layout
            position = int(height * (.53 if designing else .71))
            if not designing:
                tab_chrome = self.main_tabs.winfo_reqheight() - max(
                    tab.winfo_reqheight() for tab in (self.design_tab, self.motor_tab, self.simulation_tab))
                # Borrow preview space on small screens before clipping charts.
                minimum = self.simulation_tab.winfo_reqheight() + max(0, tab_chrome)
                position = min(height - 60, max(position, minimum))
            self.workspace.sashpos(0, position)

    def _window_resized(self, event):
        size = (event.width, event.height)
        if event.widget != self.root or size == self.window_size:
            return
        self.window_size = size
        if self.repaint_job is not None:
            self.root.after_cancel(self.repaint_job)
        self.repaint_job = self.root.after(180, self._repaint_after_resize)

    def _repaint_after_resize(self):
        self.repaint_job = None
        self.repaint_window()

    def repaint_window(self):
        if sys.platform != 'win32' or not self.root.winfo_ismapped():
            return
        # Defer redraw until the pane layout settles so resized native child
        # windows do not retain pixels from the previously visible pane.
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        outer_window = user32.GetParent
        outer_window.argtypes = [wintypes.HWND]
        outer_window.restype = wintypes.HWND
        redraw = user32.RedrawWindow
        redraw.argtypes = [wintypes.HWND, ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT]
        invalidate_children = 0x0001 | 0x0004 | 0x0080
        handle = self.root.winfo_id()
        window = outer_window(handle) or handle
        # A one-shot redraw is enough to clear stale pixels. Do not set
        # WS_EX_COMPOSITED: with Tk child windows it causes an endless
        # WM_PAINT storm that keeps the event loop 100% busy (lag, dropped
        # frames, slow clicks).
        redraw(window, None, None, invalidate_children)

    def _workspace_changed(self, event=None):
        if self.layout_job is None:
            self.layout_job = self.root.after_idle(self.arrange_panes)

    def show_page(self, key, title=None):
        self._place_workspace_sash(key not in ('发动机', '发射', '结果'))
        if key=='发动机':
            self.main_tabs.select(self.motor_tab)
        elif key in ['发射','结果']:
            self.main_tabs.select(self.simulation_tab);self.sim_tabs.select(self.pages[key])
        else:
            self.main_tabs.select(self.design_tab)
            if self.inspector_page != key:
                if self.inspector_page is not None:
                    self.pages[self.inspector_page].grid_remove()
                self.pages[key].grid(row=1, column=0, sticky='nsew')
                self.inspector_page = key
        self.current_page = key
        if key in ('概览', '项目', '箭体', '结构'):
            self.page_title.configure(text=title or {'概览':'火箭组件', '项目':'项目属性',
                                                       '箭体':'箭体与质量', '结构':'结构与静稳定'}[key])
            if key == '概览':
                self.component_home.pack_forget()
            else:
                self.component_home.pack(side='right')
            if title is None:
                self.active_component = None
                self.draw_schematic()

    def _component_selected(self, event=None):
        selected=self.component_tree.selection()
        self.active_component = selected[0] if selected else None
        self.draw_schematic()

    def _select_component(self, event=None):
        if event and event.type == tk.EventType.ButtonPress:
            item = self.component_tree.identify_row(event.y)
            if not item or self.component_tree.identify_element(event.x, event.y) == 'Treeitem.indicator':
                return
        else:
            selected = self.component_tree.selection()
            item = selected[0] if selected else 'rocket'
        self.open_component(item)

    def open_component(self, key):
        self.component_tree.selection_set(key)
        self.component_tree.focus(key)
        self.component_tree.see(key)
        if key in ('rocket', 'stage'):
            self.show_page('概览')
            return
        label, page, path = COMPONENTS.get(key, COMPONENTS['mass'])
        self.active_component = key
        self.show_page(page, title=label)
        if path:
            self.focus_field(path)
        self.draw_schematic()

    def open_project_properties(self):
        self.component_tree.selection_set('rocket')
        self.component_tree.focus('rocket')
        self.show_page('项目')
        self.focus_field('name')

    def focus_field(self, path):
        if self.focus_job is not None:
            self.root.after_cancel(self.focus_job)
        self.focus_job = self.root.after_idle(self._focus_field, path)

    def _focus_field(self, path):
        self.focus_job = None
        widget = self.fields[path][-1]
        if not widget.winfo_ismapped():
            return
        group = widget.master
        inner = group.master
        canvas = self.scrollers.get(inner)
        if canvas:
            y = group.winfo_y() + widget.winfo_y()
            canvas.yview_moveto(max(0, y - 26) / max(1, inner.winfo_height()))
        widget.focus_set()

    def add_mass_part(self):
        name=ui.ask_value(self.root,'添加质量部件','部件名称：')
        if not name:
            return
        mass=ui.ask_value(self.root,'添加质量部件','质量 / g：',kind=float,minvalue=0)
        if mass is None:
            return
        position=ui.ask_value(self.root,'添加质量部件','距头锥尖端 / mm：',kind=float,minvalue=0)
        if position is None:
            return
        self.parts_text.insert('end',f'\n{name.replace(",","，")}, {mass:g}, {position:g}')
        self.invalidate()
        self.open_component('mass')

    def refresh_preview(self):
        def action():
            self.project=self.get_project();self.draw_schematic()
        self._guard(action)

    def _scroll(self, parent):
        host = ttk.Frame(parent); host.pack(fill='both', expand=True)
        canvas = tk.Canvas(host, background=ui.PANEL, highlightthickness=0)
        scrollbar = ttk.Scrollbar(host, orient='vertical', command=canvas.yview)
        canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side='right', fill='y'); canvas.pack(side='left', fill='both', expand=True)
        inner = ttk.Frame(canvas, padding=(2, 2, 16, 10))
        self.scrollers[inner] = canvas
        window = canvas.create_window((0, 0), window=inner, anchor='nw')
        inner.bind('<Configure>', lambda e: canvas.configure(scrollregion=canvas.bbox('all')))
        canvas.bind('<Configure>', lambda e: canvas.itemconfigure(window, width=e.width))
        def wheel(e):
            steps = int(e.delta) if sys.platform == 'darwin' else int(e.delta/120)
            canvas.yview_scroll(-steps, 'units')
            return 'break'
        # Register once on the owning widget. Reusing its Tcl binding for the
        # active page avoids leaking a global command on every pointer entry.
        canvas.bind('<MouseWheel>', wheel)
        wheel_binding = canvas.bind('<MouseWheel>')
        # Scope the binding to each page's descendants; do not hijack plot scrolling.
        host.bind('<Enter>', lambda e: canvas.bind_all('<MouseWheel>', wheel_binding))
        def leave(e):
            # Moving onto a child field also sends <Leave>; keep scrolling then.
            under = host.winfo_containing(e.x_root, e.y_root)
            if under is None or not str(under).startswith(str(host)):
                canvas.unbind_all('<MouseWheel>')
        host.bind('<Leave>', leave)
        return inner

    def _group(self, parent, title):
        group = ttk.LabelFrame(parent, text=title, padding=(10, 7))
        group.pack(fill='x', pady=(0, 10))
        group.columnconfigure(1, weight=1)
        return group

    def _field(self, parent, path, label, factor=1., choices=None, boolean=False, optional=False):
        caption = ttk.Label(parent, text=label)
        variable = tk.BooleanVar() if boolean else tk.StringVar()
        if boolean:
            widget = ttk.Checkbutton(parent, variable=variable)
        elif choices:
            widget = ttk.Combobox(parent, textvariable=variable, values=list(choices.values()), state='readonly', width=18)
        else:
            widget = ttk.Entry(parent, textvariable=variable, width=18)
        ui.form_row(parent,caption,widget)
        widget.bind('<FocusIn>',lambda event:self._reveal_field(widget))
        self.variables[path] = variable
        self.fields[path] = (factor, choices, boolean, optional, label, widget)
        variable.trace_add('write', lambda *_: self.invalidate())

    def _reveal_field(self, widget):
        inner=widget.master
        while inner not in self.scrollers and inner is not self.root:
            inner=inner.master
        if inner not in self.scrollers:
            return
        canvas=self.scrollers[inner]
        top=widget.winfo_rooty()-inner.winfo_rooty()
        bottom=top+widget.winfo_height()
        visible=canvas.canvasy(0)
        if top<visible:
            canvas.yview_moveto(max(0.,top-18)/max(1,inner.winfo_height()))
        elif bottom>visible+canvas.winfo_height():
            canvas.yview_moveto((bottom-canvas.winfo_height()+18)/max(1,inner.winfo_height()))

    def _text(self, parent, height, font=ui.DATA_FONT):
        text = tk.Text(parent, height=height, font=font, wrap='none', relief='flat',
                       bg=ui.INPUT, fg=ui.TEXT, insertbackground=ui.ACCENT, padx=10, pady=10,
                       selectbackground=ui.SELECTED, selectforeground=ui.TEXT,
                       highlightbackground=ui.LINE, highlightcolor=ui.ACCENT, highlightthickness=1, undo=True)
        text.bind('<<Modified>>', lambda e, w=text: self._text_changed(w))
        return text

    def _overview_page(self):
        page = self.pages['概览']
        gallery = ttk.Frame(page)
        gallery.pack(fill='x', pady=(0, 5))
        for column in range(4):
            gallery.columnconfigure(column, weight=1, uniform='components')
        for index, (key, (label, _, _)) in enumerate(COMPONENTS.items()):
            tile = ttk.Frame(gallery, style='Metric.TFrame', padding=(1, 1))
            tile.grid(row=index//4, column=index%4, sticky='nsew', padx=(0, 7), pady=(0, 7))
            button = ttk.Button(tile, text=label, image=self.icon(key, points=14),
                                compound='top', style='Component.TButton',
                                command=lambda component=key: self.open_component(component))
            button.pack(fill='both', expand=True)
        top = self._group(self.pages['项目'], '项目资料')
        self._field(top, 'name', '项目名称')
        self._field(top, 'notes', '项目备注')

    def _motor_page(self):
        page = self.pages['发动机']
        columns = ttk.Panedwindow(page, orient='horizontal'); columns.pack(fill='both', expand=True)
        self.motor_split = columns
        columns.bind('<Map>', self._workspace_changed)
        left, right = ttk.Frame(columns), ttk.Frame(columns)
        columns.add(left, weight=3); columns.add(right, weight=2)
        inner = self._scroll(left)
        common = self._group(inner, '发动机输入')
        self._field(common, 'motor.mode', '计算模式', choices={'curve':'导入推力曲线', 'computed':'准稳态内弹道'})
        self._field(common, 'motor.dry_mass_kg', '发动机干质量 / g', 1000)
        self._field(common, 'motor.propellant_mass_kg', '曲线模式推进剂质量 / g', 1000)
        self._field(common, 'motor.position_m', '发动机干重心 / mm', 1000)
        self._field(common, 'motor.propellant_position_m', '推进剂轴向重心 / mm', 1000)
        grain = self._group(inner, '计算模式 · 药柱与燃烧室')
        for path, label, factor in [
            ('grain.outer_diameter_m','药柱外径 / mm',1000), ('grain.inner_diameter_m','药柱内径 / mm',1000),
            ('grain.length_m','单段长度 / mm',1000), ('grain.count','等尺寸段数',1),
            ('grain.density_kg_m3','密度 / kg/m³',1), ('chamber_diameter_m','燃烧室内径 / mm',1000),
            ('chamber_length_m','燃烧室长度 / mm',1000), ('throat_diameter_m','喷喉直径 / mm',1000),
            ('expansion_ratio','喷管面积膨胀比',1)]:
            self._field(grain, 'motor.'+path, label, factor)
        for path, label in [('burn_inner','内孔燃烧'), ('burn_outer','外表面燃烧'), ('burn_ends','两端面燃烧')]:
            self._field(grain, 'motor.grain.'+path, label, boolean=True)
        prop = self._group(inner, '计算模式 · 经验参数')
        for path, label, factor in [
            ('burn_a_mm_s','燃速 a / mm·s⁻¹（P取MPa）',1), ('burn_n','燃速指数 n',1),
            ('pressure_min_mpa','参数适用压力下限 / MPa',1), ('pressure_max_mpa','参数适用压力上限 / MPa',1),
            ('cstar_m_s','特征速度 c* / m/s',1), ('gamma','燃气比热比 γ',1),
            ('nozzle_efficiency','推力系数效率（0~1）',1), ('ambient_pressure_pa','固定环境绝对压力 / kPa',.001)]:
            self._field(prop, 'motor.'+path, label, factor)
        ttk.Label(right, text='推力曲线', style='PanelTitle.TLabel').pack(anchor='w', padx=12, pady=(0, 7))
        ttk.Label(right, text='每行：时间(s), 推力(N), 可选剩余质量(kg)\n须从 0 秒开始，时间递增，首尾推力为 0。',
                  wraplength=380, style='Subtitle.TLabel').pack(anchor='w', padx=15, pady=(0, 10))
        self.tool_button(right, '导入推力记录…', self.import_motor, 'open').pack(anchor='w', padx=12, pady=(0, 8))
        self.curve_text = self._text(right, 16)
        self.curve_text.pack(fill='both', expand=True, padx=(15, 0))
        ttk.Label(right, text='未给剩余质量时采用质量流量与推力成比例近似。计算模式不使用右侧曲线，也不会改写原曲线。',
                  wraplength=380, style='Subtitle.TLabel').pack(anchor='w', padx=15, pady=12)

    def _body_page(self):
        page = self.pages['箭体']
        left = ttk.Frame(page); left.pack(side='left', fill='both', expand=True, padx=(0, 20))
        right = ttk.Frame(page); right.pack(side='left', fill='both', expand=True)
        form=self._scroll(left)
        group = self._group(form, '箭体与尾翼几何')
        self._field(group,'body.nose_shape','头锥形状',choices=NOSE_SHAPES)
        for path, label, factor in [
            ('diameter_m','箭体直径 / mm',1000), ('length_m','整箭总长 / mm',1000),
            ('nose_length_m','头锥长度 / mm',1000), ('drag_coefficient','常数模式基准 Cd',1),
            ('fin_count','尾翼数量（3 或 4）',1), ('fin_root_m','尾翼根弦 / mm',1000),
            ('fin_tip_m','尾翼梢弦 / mm',1000), ('fin_span_m','单片外露翼展 / mm',1000),
            ('fin_sweep_m','梢前缘后掠距离 / mm',1000), ('fin_position_m','根前缘距头尖 / mm',1000)]:
            self._field(group, 'body.'+path, label, factor)
        transition=self._group(form,'圆台收缩段')
        self._field(transition,'body.transition_length_m','长度 / mm（0表示无）',1000)
        self._field(transition,'body.transition_position_m','前缘距头尖 / mm（空=置于尾部）',1000,optional=True)
        self._field(transition,'body.aft_diameter_m','后段直径 / mm（启用时填写）',1000,optional=True)
        ttk.Label(form,text='尾翼可放在收缩段前、后的等径段，根弦不能跨过收缩段；形状不会自动改写质量表。',
                  style='Subtitle.TLabel',wraplength=360).pack(anchor='w',padx=12,pady=(3,10))
        aero=self._group(form,'阻力模型与全局标定倍率')
        self._field(aero,'body.drag_model','阻力模式',choices={'constant':'常数阻力系数','geometry':'按几何与速度估算'})
        self._field(aero,'body.crossflow_enabled','标准模型实验横流（兼容模式自动启用，1.6 忽略）',boolean=True)
        self._field(aero,'body.drag_scale','全局倍率 k')
        self._field(aero,'body.drag_scale_std','k 标准差（未估计可留空）',optional=True)
        self._field(aero,'body.surface_roughness_m','表面粗糙度 / μm',1e6)
        self._field(aero,'body.fin_thickness_m','尾翼厚度 / mm',1000)
        self._field(aero,'body.fin_profile','尾翼截面',choices={'square':'平板直角边','rounded':'圆前缘与圆后缘','airfoil':'圆前缘与尖后缘'})
        self._field(aero,'body.powered_base_diameter_m','底部有效喷流直径 / mm（未知=0）',1000)
        lug=self._group(form,'导轨凸起（等效导向管）')
        for key,label,factor in [('launch_lug_count','数量（0表示无）',1),
                ('launch_lug_outer_diameter_m','外径 / mm',1000),('launch_lug_inner_diameter_m','内径 / mm',1000),
                ('launch_lug_length_m','长度 / mm',1000)]:
            self._field(lug,'body.'+key,label,factor)
        ttk.Label(right, text='整箭干质量分项', style='PanelTitle.TLabel').pack(anchor='w', pady=(0, 8))
        ttk.Label(right, text='每行：名称, 质量(g), 重心位置(mm), 长度(mm), 半径(mm)\n后两项可省略；惯量按细圆筒近似，不含发动机和推进剂。',
                  style='Subtitle.TLabel', wraplength=460).pack(anchor='w', pady=(0, 12))
        self.parts_text = self._text(right, 16, font=ui.BODY_FONT)
        self.parts_text.configure(width=24)
        self.parts_text.pack(fill='both', expand=True)
        ttk.Label(right, text='轴向坐标统一从头锥尖端向尾部为正。壳体几何计算得到的质量仅作参考；若采用该值，请在这里替换相应部件质量。',
                  wraplength=460, style='Subtitle.TLabel').pack(anchor='w', pady=16)

    def _structure_page(self):
        inner = self._scroll(self.pages['结构'])
        group = self._group(inner, '发动机壳体与端盖连接件 · 简化内压校核')
        self._field(group, 'structure.pressure_pa', '校核表压 / MPa（空白=用内弹道）', 1e-6, optional=True)
        for path, label, factor in [
            ('diameter_m','壳体内径 / mm',1000), ('thickness_m','壳体壁厚 / mm',1000),
            ('length_m','壳体长度 / mm',1000), ('density_kg_m3','壳体密度 / kg/m³',1),
            ('allowable_stress_pa','材料许用应力 / MPa',1e-6), ('safety_factor','额外安全系数',1),
            ('bolt_count','连接件数量',1), ('bolt_effective_area_m2','单件有效受拉面积 / mm²',1e6),
            ('bolt_allowable_pa','连接件许用应力 / MPa',1e-6)]:
            self._field(group, 'structure.'+path, label, factor)
        ttk.Label(inner, text='曲线模式没有室压数据时，校核表压必须单独给定，否则标为“未计算”。\n薄壁条件：壁厚 / 内半径 ≤ 0.1。连接件采用端盖轴向压力载荷与给定有效面积，不包含螺纹啮合、剪切、预紧与热效应。\n静稳定采用原始 Barrowman 小迎角近似，相关尺寸与质量在箭体页编辑。',
                  wraplength=990, style='Subtitle.TLabel').pack(anchor='w', pady=8)
        self.structure_text = tk.StringVar(value='运行后在结果页查看校核结果、压心和静稳定裕度。')
        ttk.Label(inner, textvariable=self.structure_text, wraplength=990).pack(anchor='w', pady=10)

    def _launch_page(self):
        inner = self._scroll(self.pages['发射'])
        group = self._group(inner, '发射条件 · 东北天坐标')
        for path, label, factor in [('altitude_m','发射点绝对海拔 / m',1), ('rail_length_m','有效导轨长度 / m（0=无导轨）',1),
                                    ('temperature_k','海平面基准温度 / K',1), ('sea_level_pressure_pa','海平面基准压力 / kPa',.001)]:
            self._field(group, 'launch.'+path, label, factor)
        self._field(group,'launch.ground_pressure_pa','发射点实测气压 / kPa（可留空）',.001,optional=True)
        self._field(group,'launch.temperature_offset_k','标准大气温度偏差 / K')
        self._field(group,'launch.variable_gravity','重力随绝对海拔变化',boolean=True)
        self._field(group,'launch.rail_tilt_deg','导轨偏离竖直 / °')
        self._field(group,'launch.rail_azimuth_deg','导轨方位（北起顺时针）/ °')
        attitude=self._group(inner,'箭轴姿态')
        from .compatibility import LABELS
        self._field(attitude,'attitude.physics','物理模型（兼容模式需 B 档）',choices=LABELS)
        self._field(attitude,'attitude.mode','姿态模型',choices={'A':'A 档 · 快速预估（落点不可靠）','B':'B 档 · 五自由度','fixed':'旧项目 · 固定箭轴'})
        for path,label,factor in [('freeze_speed_m_s','低速冻结阈值 / m/s',1),('max_step_s','B 档最大步长 / s',1),
            ('pitch_damping_factor','分组件线性气动阻尼倍率',1),
            ('jet_damping_factor','喷流阻尼倍率',1),('thrust_tilt_east_deg','局部东向推力偏角 / °',1),
            ('thrust_tilt_north_deg','局部北向推力偏角 / °',1),('thrust_offset_east_m','局部东向推力偏心 / mm',1000),
            ('thrust_offset_north_m','局部北向推力偏心 / mm',1000)]:self._field(attitude,'attitude.'+path,label,factor)
        wind=self._group(inner,'风廓线与可复现阵风')
        self._field(wind,'wind.mode','风廓线',choices={'constant':'定常风','power':'幂律廓线','table':'高空风表插值'})
        for path,label in [('speed_m_s','测风高度平均风速 / m/s'),('direction_deg','风的来向（北风 0°）/ °'),
            ('reference_height_m','测风高度 / m'),('shear_exponent','幂律风切指数（开阔地约 0.14）'),
            ('gust_fraction','阵风标准差 / 平均风速'),('gust_tau_s','阵风相关时间 / s'),
            ('gust_step_s','阵风离散间隔 / s'),('seed','阵风随机种子')]:self._field(wind,'wind.'+path,label)
        self._field(wind,'wind.gust_enabled','启用 OU 阵风',boolean=True)
        ttk.Label(wind,text='高空风表：每行 高度(m), 向东风速(m/s), 向北风速(m/s)',style='Subtitle.TLabel').grid(row=1000,column=0,columnspan=2,sticky='w')
        self.wind_table_text=self._text(wind,5);self.wind_table_text.grid(row=1001,column=0,columnspan=2,sticky='ew')
        self.wind_table_text.bind('<<Modified>>',lambda event:self._text_changed(self.wind_table_text))
        group = self._group(inner, '回收装置')
        self._field(group, 'recovery.mode', '首伞触发', choices={'apogee':'最高点后延时', 'altitude':'下降穿越指定高度', 'motor_delay':'燃尽后发动机延时', 'none':'不使用降落伞'})
        for path, label in [('delay_s','满足条件后延时 / s'), ('deploy_altitude_m','下降开伞高度 / m（相对发射点）'),
                            ('area_m2','降落伞有效面积 / m²'), ('drag_coefficient','降落伞阻力系数 Cd')]:
            self._field(group, 'recovery.'+path, label)
        self._field(group,'motor.ejection_delay_s','发动机药包延时 / s（可留空）',optional=True)
        self._field(group,'motor.length_m','发动机长度（惯量）/ mm',1000)
        self._field(group,'motor.diameter_m','发动机直径（惯量）/ mm',1000)
        self._field(group,'motor.nozzle_position_m','喷口距头尖 / mm（留空取箭尾）',1000,optional=True)
        self._field(group,'recovery.inflation_time_s','首伞充气时间 / s')
        self._field(group,'recovery.opening_coefficient','经验开伞载荷系数')
        self._field(group,'recovery.main.enabled','启用主伞（首伞作为减速伞）',boolean=True)
        self._field(group,'recovery.main.mode','主伞触发',choices={'apogee':'最高点后延时','altitude':'下降高度','motor_delay':'发动机延时'})
        for path,label in [('delay_s','主伞附加延时 / s'),('deploy_altitude_m','主伞触发高度 / m'),
            ('area_m2','主伞有效面积 / m²'),('drag_coefficient','主伞 Cd'),('inflation_time_s','主伞充气时间 / s'),
            ('opening_coefficient','主伞经验载荷系数')]:self._field(group,'recovery.main.'+path,label)
        self._field(group,'recovery.main_replace_drogue','主伞充气时逐渐替代减速伞',boolean=True)
        group = self._group(inner, '数值求解')
        self._field(group,'solver.method','积分器',choices={'LSODA':'LSODA · 自动刚性切换','DOP853':'DOP853 · 高阶显式','Radau':'Radau · 隐式','RK45':'RK45 · 旧项目兼容'})
        for path, label in [('output_step_s','曲线输出间隔 / s'), ('max_step_s','积分最大步长 / s'),
                            ('rtol','积分相对容差'), ('max_time_s','最大仿真时间 / s')]:
            self._field(group, 'solver.'+path, label)
        self._field(group,'solver.atol','积分绝对容差')
        ttk.Label(inner, text='高度相对发射点；大气与重力按绝对海拔计算，开伞后切回点质量。开伞载荷为经验系数 × 动压 × 有效 CdA。',
                  wraplength=990, style='Subtitle.TLabel').pack(anchor='w')

    def _results_page(self):
        row = ttk.Frame(self.pages['结果'])
        row.pack(fill='x', pady=(0, 7))
        ttk.Label(row, textvariable=self.results_banner, style='Subtitle.TLabel').pack(side='left')
        self.popout_button = self.tool_button(row, '打开图表窗口', self.popout_plot, 'fit', state='disabled')
        self.popout_button.pack(side='right')
        strip = ttk.Frame(self.pages['结果'])
        strip.pack(fill='x', pady=(0, 8))
        self.result_metrics = {}
        # Keep one fixed-height overview row. Model diagnostics belong in the
        # scrollable summary so small windows still have room for the plot.
        for i, (key, title) in enumerate([('apogee_m','最高高度'), ('max_speed_m_s','最大速度'),
                                          ('flight_time_s','仿真时长'), ('landing_speed_m_s','落地速度')]):
            card = ttk.Frame(strip, style='Metric.TFrame', padding=(12, 5))
            card.grid(row=0, column=i, sticky='nsew', padx=(0, 5) if i < 3 else 0)
            strip.columnconfigure(i, weight=1, uniform='metric')
            ttk.Label(card, text=title, style='MetricCaption.TLabel').pack(anchor='w')
            value = tk.StringVar(value='—')
            self.result_metrics[key] = value
            ttk.Label(card, textvariable=value, style='MetricValue.TLabel').pack(anchor='w')
        panes = ttk.Panedwindow(self.pages['结果'], orient='horizontal'); panes.pack(fill='both', expand=True)
        self.results_split=panes
        panes.bind('<Map>', self._workspace_changed)
        left, right = ttk.Frame(panes,width=350,height=200), ttk.Frame(panes,width=700,height=200)
        left.pack_propagate(False);right.pack_propagate(False)
        panes.add(left, weight=1); panes.add(right, weight=3)
        self.result_text = tk.Text(left, width=30, font=ui.BODY_FONT, wrap='word',
                                   bg=ui.INPUT, fg=ui.TEXT, relief='flat', padx=11, pady=9,
                                   selectbackground=ui.SELECTED, state='disabled')
        self.result_text.tag_configure('diagnostic_warning', foreground=ui.WARNING, font=ui.BOLD_FONT)
        summary_bar=ttk.Scrollbar(left,command=self.result_text.yview)
        summary_bar.pack(side='right',fill='y')
        self.result_text.configure(yscrollcommand=summary_bar.set)
        self.result_text.pack(fill='both', expand=True, padx=(0, 10))
        self.plot_tabs = ttk.Notebook(right); self.plot_tabs.pack(fill='both', expand=True)
        self.plot_frames = {}
        for key, title in [('flight','飞行曲线'), ('motor','发动机'), ('stability','静稳定'),
                           ('aerodynamics','阻力分量'),('calibration','实飞对比'),('events','飞行事件')]:
            f = ttk.Frame(self.plot_tabs)
            f.pack_propagate(False)
            self.plot_tabs.add(f, text=title)
            self.plot_frames[key] = f
        self.event_tree = ttk.Treeview(self.plot_frames['events'], columns=('event','time','height','speed'), show='headings')
        for key, label in [('event','事件'), ('time','时间 / s'), ('height','高度 / m'), ('speed','速度 / m/s')]:
            self.event_tree.heading(key, text=label); self.event_tree.column(key, width=110, anchor='center')
        self.event_tree.pack(fill='both', expand=True, padx=12, pady=12)
        self.plots_built = set()
        self.plot_tabs.bind('<<NotebookTabChanged>>', self._queue_visible_plot)
        self.plot_tabs.bind('<Map>', self._queue_visible_plot)

    def _text_changed(self, widget):
        if widget.edit_modified():
            self.invalidate()
            widget.edit_modified(False)

    def invalidate(self):
        if self.loading:
            return
        self._stop_comparison()
        self._remove_curve_preview()
        self.revision += 1
        self.dirty = True
        self.stale = True
        self.export_button.state(['disabled'])
        self.status.set('参数已修改，运行仿真可更新结果。')
        self.results_banner.set('参数已修改 · 以下数据来自上次仿真' if self.result else '等待运行仿真')
        if self.preview_job is not None:
            self.root.after_cancel(self.preview_job)
        self.preview_job=self.root.after(32,self._update_live_preview)

    def _update_live_preview(self):
        self.preview_job = None
        try:
            self.project = self.get_project()
            self._sync_component_tree()
            self.draw_schematic()
        except ProjectError:
            pass

    def load_into_form(self, p):
        p=without_source_fields(p)
        self.loading = True
        self.clear_results()
        self.project = copy.deepcopy(p)
        if getattr(self,'dispersion_window',None) is not None and not self.dispersion_window.closed:
            from .dispersion import project_config
            self.dispersion_window._set_config(project_config(p))
        for path, variable in self.variables.items():
            factor, choices, boolean, optional, label, widget = self.fields[path]
            value = get_value(p, path)
            if boolean:
                variable.set(value)
            elif choices:
                variable.set(choices[value])
            elif value is None:
                variable.set('')
            elif isinstance(value, (float, int)):
                variable.set(f'{value*factor:.10g}')
            else:
                variable.set(value)
        self.curve_text.delete('1.0','end')
        self.curve_text.insert('1.0', '\n'.join(', '.join(f'{x:.10g}' for x in row) for row in p['motor']['curve']))
        self.parts_text.delete('1.0','end')
        self.parts_text.insert('1.0', '\n'.join(f"{x['name']}, {x['mass_kg']*1000:.10g}, {x['position_m']*1000:.10g}, {x.get('length_m',0)*1000:.10g}, {x.get('radius_m',p['body']['diameter_m']/2)*1000:.10g}" for x in p['body']['parts']))
        self.wind_table_text.delete('1.0','end');self.wind_table_text.insert('1.0','\n'.join(', '.join(f'{v:g}' for v in row) for row in p['wind']['table']))
        self.wind_table_text.edit_modified(False)
        self.curve_text.edit_modified(False); self.parts_text.edit_modified(False)
        self.loading = False
        self.invalidate()
        self.dirty = False
        self.status.set('项目已载入')
        self._update_title()
        self._sync_component_tree()
        self.draw_schematic()

    def _update_title(self):
        name = self.filepath.name if self.filepath else '未保存的新项目'
        self.root.title(f'{name} - {APP_NAME}')

    def _sync_component_tree(self):
        self.component_tree.item('rocket', text=' ' + self.project['name'])
        parts = self.project['body']['parts']
        children = self.component_tree.get_children('mass')
        for i, part in enumerate(parts):
            item = f'part_{i}'
            label = f" {part['name']} · {part['mass_kg']*1000:g} g"
            if self.component_tree.exists(item):
                self.component_tree.item(item, text=label)
            else:
                self.component_tree.insert('mass', 'end', iid=item, text=label, image=self.icon('part', ui.MUTED))
        if len(children) > len(parts):
            self.component_tree.delete(*children[len(parts):])

    def clear_results(self):
        self._stop_comparison()
        self._remove_curve_preview()
        self.result=None
        self.overview_text.set('等待有效的设计参数')
        self.structure_text.set('尚未运行当前项目的结构与静稳定计算。')
        self.result_text.configure(state='normal');self.result_text.delete('1.0','end')
        self.result_text.insert('1.0','尚未运行当前项目。');self.result_text.configure(state='disabled')
        self._clear_plots()
        for kind in ['flight','motor','stability','aerodynamics','calibration']:
            placeholder = ttk.Label(self.plot_frames[kind], text='运行仿真后显示曲线', style='Subtitle.TLabel')
            placeholder.place(relx=.5, rely=.5, anchor='center')
        for child in self.event_tree.get_children():
            self.event_tree.delete(child)
        self.results_banner.set('等待运行仿真')
        self.popout_button.state(['disabled'])
        for value in self.result_metrics.values():
            value.set('—')

    def get_project(self,include_montecarlo=True):
        p = copy.deepcopy(self.project)
        defaults = default_project()
        for path, variable in self.variables.items():
            factor, choices, boolean, optional, label, widget = self.fields[path]
            raw = variable.get()
            try:
                if choices:
                    value = next(k for k, v in choices.items() if v == raw)
                elif boolean:
                    value = bool(raw)
                elif optional and not str(raw).strip():
                    value = None
                elif isinstance(get_value(defaults, path), (float, int)) or optional:
                    value = float(raw)/factor
                else:
                    value = str(raw)
            except (ValueError, StopIteration) as e:
                widget.focus_set()
                raise ProjectError(f'{label}：请输入有效数值或选项（{path}）') from e
            put_value(p, path, value)
        try:
            curve = self.curve_text.get('1.0','end').strip()
            p['motor']['curve'] = [[float(v.strip()) for v in line.split(',')] for line in curve.splitlines() if line.strip()]
        except ValueError as e:
            raise ProjectError('推力曲线：每行需要逗号分隔的数值') from e
        parts = []
        for line in self.parts_text.get('1.0','end').splitlines():
            if not line.strip():
                continue
            values = line.split(',')
            try:
                name,mass,pos=values[:3]
                part={'name':name.strip(),'mass_kg':float(mass)/1000,'position_m':float(pos)/1000}
                if len(values)==5:part.update(length_m=float(values[3])/1000,radius_m=float(values[4])/1000)
                elif len(values)!=3:raise ValueError('需要三列或五列')
                parts.append(part)
            except ValueError as e:
                raise ProjectError('质量分项：每行需要名称、质量(g)、位置(mm)，可追加长度(mm)、半径(mm)') from e
        p['body']['parts'] = parts
        if include_montecarlo and self.dispersion_window is not None and not self.dispersion_window.closed:
            p['montecarlo']=self.dispersion_window.get_config(persist=False)
        try:p['wind']['table']=[[float(v.strip()) for v in line.split(',')] for line in self.wind_table_text.get('1.0','end').splitlines() if line.strip()]
        except ValueError as error:raise ProjectError('高空风表需要每行高度、东风速、北风速') from error
        validate_project(p)
        return p

    def _queue_schematic(self, event=None):
        if self.schematic_job is None:
            self.schematic_job = self.root.after(16, self._redraw_schematic)

    def _redraw_schematic(self):
        self.schematic_job = None
        self.draw_schematic()

    def draw_schematic(self):
        if not hasattr(self, 'schematic'):
            return
        p = self.result['project'] if self.result and not self.stale else self.project
        body = p['body']
        c = self.schematic
        c.delete('all')
        width, height = c.winfo_width(), c.winfo_height()
        if width <= 145 or height < 90:
            return
        length = body['length_m']
        radius = body['diameter_m']/2
        extent = radius + body['fin_span_m']
        scale = min((width - 145)/length, max(40, height - 98)/(2*extent))
        visible_length = length * scale
        x0, y = (width - visible_length)/2, height/2 + 8
        half = radius * scale
        nose = x0 + body['nose_length_m'] * scale
        tail = x0 + visible_length
        # Pick a readable ruler interval and use the same scale on both axes.
        desired = 96 / scale
        decade = 10 ** math.floor(math.log10(desired))
        step = next(v * decade for v in (1, 2, 5, 10) if v * decade >= desired)
        minor = step/5
        ruler = 32
        for tick in range(math.ceil((27-x0)/(minor*scale)), math.floor((width-14-x0)/(minor*scale))+1):
            xx = x0 + tick * minor * scale
            major = tick % 5 == 0
            c.create_line(xx, ruler, xx, height-13, fill=ui.LINE if major else ui.SURFACE)
            c.create_line(xx, ruler, xx, ruler+(8 if major else 4), fill=ui.DIM if major else ui.LINE)
            if major:
                c.create_text(xx, ruler-8, text=f'{tick*minor*100:g}', fill=ui.MUTED, font=ui.SMALL_FONT)
        for tick in range(math.ceil((ruler-y)/(minor*scale)), math.floor((height-13-y)/(minor*scale))+1):
            yy = y + tick * minor * scale
            major = tick % 5 == 0
            c.create_line(27, yy, width-14, yy, fill=ui.LINE if major else ui.SURFACE)
        c.create_line(27, ruler, width-14, ruler, fill=ui.LINE)
        c.create_line(27, ruler, 27, height-13, fill=ui.LINE)
        c.create_text(9, ruler-8, text='cm', fill=ui.MUTED, anchor='w', font=ui.SMALL_FONT)

        def paint(key):
            if self.active_component == key:
                return {'fill': ui.SELECTED, 'outline': ui.ACCENT, 'width': 2}
            return {'fill': ui.SURFACE, 'outline': ui.ACCENT, 'width': 1.6}

        if body.get('nose_shape','conical')=='conical':
            c.create_polygon(x0,y,nose,y-half,nose,y+half,tags=('nose','component'),**paint('nose'))
        else:
            profile=[(x0+body['nose_length_m']*i/64*scale,nose_radius(body,body['nose_length_m']*i/64)*scale) for i in range(65)]
            points=[value for xx,rr in profile for value in (xx,y-rr)]
            points.extend(value for xx,rr in reversed(profile) for value in (xx,y+rr))
            c.create_polygon(*points,tags=('nose','component'),**paint('nose'))
        transition=contraction(body)
        if transition:
            start=x0+transition.position_m*scale;end=x0+transition.end_m*scale
            aft_half=transition.aft_radius_m*scale
            c.create_rectangle(nose,y-half,start,y+half,tags=('tube','component'),**paint('tube'))
            c.create_polygon(start,y-half,end,y-aft_half,end,y+aft_half,start,y+half,
                             tags=('transition','component'),**paint('transition'))
            if end<tail-1e-8:
                c.create_rectangle(end,y-aft_half,tail,y+aft_half,tags=('tube','component'),**paint('tube'))
        else:
            c.create_rectangle(nose,y-half,tail,y+half,tags=('tube','component'),**paint('tube'))
        fx = x0 + body['fin_position_m'] * scale
        root = body['fin_root_m'] * scale
        sweep = body['fin_sweep_m'] * scale
        tip = body['fin_tip_m'] * scale
        mount_half=body_radius(body,body['fin_position_m']+body['fin_root_m']/2)*scale
        fin_extent=mount_half+body['fin_span_m']*scale
        for sign in (-1, 1):
            c.create_polygon(fx, y+sign*mount_half, fx+root, y+sign*mount_half,
                             fx+sweep+tip, y+sign*fin_extent, fx+sweep, y+sign*fin_extent,
                             tags=('fins', 'component'), **paint('fins'))
        c.create_line(27,y,width-14,y,fill='#52657f',dash=(8,6))
        mx = x0 + p['motor']['position_m'] * scale
        motor_color = ui.WARNING
        motor_half = min(.04, length / 8)*scale
        c.create_rectangle(max(x0,mx-motor_half), y-half*.6, min(tail,mx+motor_half), y+half*.6,
                           outline=motor_color, dash=(4,3), tags=('motor','component'))
        c.tag_bind('component', '<Double-1>', self._open_preview_component)

        caption = f"全长 {length*1000:g} mm   ·   直径 {body['diameter_m']*1000:g} mm"
        c.create_text(42, 57, text=caption, fill=ui.MUTED, anchor='w', font=ui.SMALL_FONT)
        analysis = self._preview_analysis(p)
        if analysis and self.show_markers.get() and height > 105:
            marks = [(analysis['cg_initial_m'],'重心',ui.ACCENT), (analysis['cp_m'],'压心',ui.WARNING)]
            for index, (position, label, color) in enumerate(marks):
                xx = x0 + position*scale
                direction = -1 if index == 0 else 1
                label_y = y + direction * (half + 26)
                c.create_line(xx, y, xx, label_y - direction*9, fill=color, dash=(3,3))
                c.create_oval(xx-5,y-5,xx+5,y+5,fill=ui.VIEW,outline=color,width=2)
                c.create_text(xx,label_y,text=label,fill=color,font=ui.SMALL_FONT)
        if analysis:
            self.overview_text.set(f"起飞质量 {analysis['initial_mass_kg']*1000:.1f} g   ·   静稳定裕度 {analysis['stability_initial_cal']:.2f} cal")
        else:
            self.overview_text.set('质量与静稳定数据待更新')

    def _preview_analysis(self, project):
        if self.result and not self.stale:
            return self.result['analysis']
        if self.preview_project is not project:
            if self.preview_future is not None:
                self.preview_future.cancel()
            self.preview_project = project
            self.preview_analysis = None
            self.preview_future = self.preview_executor.submit(_analyze_preview, project)
            self._queue_poll()
        return self.preview_analysis

    def _poll_preview(self):
        if self.preview_future is not None and self.preview_future.done():
            completed, self.preview_future = self.preview_future, None
            try:
                self.preview_analysis = completed.result()
            except Exception:
                log.exception('Could not update design preview')
            if self.preview_analysis is not None and self.preview_project is self.project:
                self._queue_schematic()

    def _open_preview_component(self, event):
        current = self.schematic.find_withtag('current')
        if current:
            self.open_component(self.schematic.gettags(current[0])[0])

    def _guard(self, function):
        try:
            return function()
        except Exception as e:
            messagebox.showerror('操作未完成', str(e), parent=self.root)
            return None

    def new_project(self):
        if self.busy:
            self.status.set('仿真计算中，请先取消或等待完成后再新建项目。')
            return
        if not self._confirm_discard():
            return
        p = default_project()
        p['name'] = '未命名火箭项目'
        p['notes'] = ''
        self.filepath = None
        self.result = None
        self.load_into_form(p)
        self.component_tree.selection_set('rocket')
        self.component_tree.focus('rocket')
        self.show_page('概览')
        self.status.set('已新建项目（参数取自默认模板，可在组件树中逐项修改）')

    def open_project(self):
        if self.busy:
            return
        path = filedialog.askopenfilename(filetypes=[('火箭项目','*.json')], parent=self.root)
        if path:
            def action():
                p = load_project(path)
                if not self._confirm_discard():
                    return
                self.filepath = Path(path); self.result = None
                self.load_into_form(p)
                self.show_page('概览')
            self._guard(action)

    def save(self):
        def action():
            p = self.get_project()
            path = filedialog.asksaveasfilename(defaultextension='.json', initialfile=(self.filepath.name if self.filepath else '火箭项目.json'), filetypes=[('火箭项目','*.json')], parent=self.root)
            if path:
                save_project(p, path); self.filepath = Path(path)
                self.dirty=False
                self._update_title()
                self.status.set('项目已保存：'+path)
                return True
            return False
        return self._guard(action)

    def _confirm_discard(self):
        if not self.dirty:
            return True
        answer=messagebox.askyesnocancel('未保存的项目','是否保存当前项目？\n“否”放弃编辑，“取消”保留当前项目。',parent=self.root)
        if answer is None:
            return False
        return bool(self.save()) if answer else True

    def check(self):
        def action():
            from .motor import build_motor
            from .kernel import integrate_flight
            from .validity import flight_lines

            p = self.get_project(); m = build_motor(p)
            self.project = p; self.draw_schematic()
            from .model_sensitivity import annotate
            flight=integrate_flight(p,m,{'skip_risk':True},retain_samples=False,stop_at_rail_exit=True)
            annotate(flight,reason='incomplete')
            diagnostic=flight['assessment']
            warning=bool(diagnostic['model_flags'] or diagnostic['launch_flags'] or diagnostic.get('scope_flags') or diagnostic.get('error_flags'))
            self.status.set('发射条件检查完成 · '+('有提示，需复核' if warning else '未触发筛查提示'))
            text='仅检查至离轨；完整飞行最大攻角和马赫数请运行仿真。\n\n'+'\n'.join(
                line for line in flight_lines(flight['summary'],diagnostic)
                if not line.startswith(('自由飞行最大攻角','最大攻角对应动压','最大相对空气马赫数')))
            (messagebox.showwarning if warning else messagebox.showinfo)('发射条件检查',text,parent=self.root)
        self._guard(action)

    def import_motor(self):
        path = filedialog.askopenfilename(filetypes=[('推力曲线', ('*.csv', '*.eng')), ('CSV','*.csv'), ('RASP','*.eng')], parent=self.root)
        if not path:
            return
        def action():
            from .motor import build_motor, read_curve, read_eng

            measurement=None
            if Path(path).suffix.lower() == '.eng':
                records = read_eng(path)
                index = 0
                if len(records) > 1:
                    label='\n'.join(f"{i+1}. {r['name']}" for i,r in enumerate(records))
                    selected=ui.ask_value(self.root,'选择发动机记录',label+'\n输入记录序号：',kind=int,minvalue=1,maxvalue=len(records))
                    if selected is None:
                        return
                    index=selected-1
                record=records[index]
                curve=record['curve']
            else:
                record=None
                from .measurements import inspect_csv
                data=inspect_csv(path)
                if {'elapsed_ms','force_N'}.issubset(data['columns']):
                    from .thrust_import import choose_hx711_import
                    imported=choose_hx711_import(self.root,path,data)
                    if imported is None:
                        return
                    curve=imported['curve'];measurement=imported['measurement']
                else:
                    curve=read_curve(path)
            # Validate prospective input before replacing the editor.
            p=self.get_project(); p['motor'].update(mode='curve',curve=curve)
            p['motor'].pop('measurement',None)
            if measurement:
                p['motor']['measurement']=measurement
            if record:
                p['motor'].update(propellant_mass_kg=record['propellant_mass_kg'],dry_mass_kg=record['dry_mass_kg'])
                for key in ('length_m','diameter_m','ejection_delays_s','ejection_delay_s'):p['motor'][key]=record[key]
                if len(record['ejection_delays_s'])>1:
                    selected=ui.ask_value(self.root,'发动机药包延时','可选延时：'+', '.join(str(v) for v in record['ejection_delays_s'])+' 秒；请输入本次使用值：',kind=float,minvalue=0)
                    if selected is None:return
                    if selected not in record['ejection_delays_s']:raise ProjectError('请选择 .eng 中列出的延时')
                    p['motor']['ejection_delay_s']=selected
            build_motor(p)
            self.load_into_form(p)
            self.dirty = True
            self.status.set('已导入发动机曲线 · '+Path(path).name)
        self._guard(action)

    def _remove_curve_preview(self):
        if self.curve_preview is not None:
            self.curve_preview.destroy()
            self.curve_preview = None

    def _show_curve_preview(self, points):
        from .curve_preview import paint
        parent = self.plot_frames['flight']
        self._remove_curve_preview()
        canvas = tk.Canvas(parent, background='#ffffff', highlightthickness=0)
        self.curve_preview = canvas
        canvas.place(x=0,y=0,relwidth=1.,relheight=1.)
        paint(canvas, points, parent.winfo_width(), parent.winfo_height())
        canvas.bind('<Configure>', lambda event: paint(canvas,points,event.width,event.height))
        self.results_banner.set('粗步长预览 · 完整结果计算中')
        canvas.update_idletasks()

    def _stop_comparison(self):
        if self.compare_stop is not None:
            if self.workers is not None:
                self.workers.cancel()
            self.compare_stop.set()
            self.compare_stop = None
        if self.compare_job is not None:
            self.root.after_cancel(self.compare_job)
            self.compare_job = None
        if self.compare_future is not None:
            self.compare_future.cancel()
            self.compare_future = None

    def _start_comparison(self):
        self.compare_job = None
        if self.closed or self.stale or not self.result or self.compare_stop is None:
            return
        from .model_sensitivity import evaluate
        from .motor import build_motor
        project, flight, stop = self.result['project'], self.result['flight'], self.compare_stop
        def compare():
            return evaluate(project,build_motor(project,stop),{},flight,
                            None if project['solver']['method']=='LSODA' else stop)
        if self.workers is not None:
            try:
                self.compare_future = self.workers.comparison(project,flight)
            except RuntimeError:
                log.exception('Model comparison worker unavailable')
                self.workers.close()
                self.workers = None
        if self.workers is None:
            self.compare_future = self.preview_executor.submit(compare)
        self._queue_poll()

    def _poll_comparison(self):
        if self.compare_future is None or not self.compare_future.done():
            return
        from .model_sensitivity import annotate
        completed, self.compare_future = self.compare_future, None
        self.compare_stop = None
        if self.closed or self.stale or not self.result:
            return
        flight = self.result['flight']
        try:
            pairs = completed.result()
        except Exception:
            log.exception('Additional model diagnostics failed')
            annotate(flight,reason='failed')
        else:
            annotate(flight,pairs)
        self._write_summary(self.result)
        self.status.set('仿真完成 · '+STATUS_LABELS[flight['status']])
        if self.export_future is None:
            self.export_button.state(['!disabled'])
        if self.smoke_path:
            self._finish_smoke()

    def run(self):
        if self.busy:
            return
        p=self._guard(self.get_project)
        if p is None:
            return
        self.project=copy.deepcopy(p)
        if self.preview_job is not None:
            self.root.after_cancel(self.preview_job)
            self.preview_job = None
            self._sync_component_tree()
        self._stop_comparison()
        self._remove_curve_preview()
        self.busy=True; self.cancel.clear(); self.run_revision=self.revision
        if self.main_tabs.select()!=str(self.simulation_tab) or self.sim_tabs.select()!=str(self.pages['结果']):
            self.show_page('结果')
        if self.plot_tabs.select()!=str(self.plot_frames['flight']):
            self.plot_tabs.select(self.plot_frames['flight'])
        self.results_banner.set('计算中 · 已有数据来自上次仿真' if self.result else '计算中')
        self.popout_button.state(['disabled'])
        self.run_button.state(['disabled']); self.cancel_button.state(['!disabled']); self.export_button.state(['disabled'])
        self.cancel_button.pack(side='right', padx=(6, 6), before=self.run_button)
        self.progress.pack(side='right', padx=(6, 3))
        self.status.set('正在计算发动机、结构、静稳定与飞行回收…'); self.progress.start(40)
        messages, cancel = self.messages, self.cancel
        def work():
            try:
                from .pipeline import run_project

                from .curve_preview import quick_curve
                try:
                    points = quick_curve(p,cancel)
                    if points:
                        messages.put(('curve_preview',points))
                except Exception:
                    log.debug('Skipped provisional chart',exc_info=True)
                result = run_project(p,None if p['solver']['method']=='LSODA' else cancel,compare_models=False)
                if cancel.is_set():
                    raise ProjectError('计算已取消')
                _plot_widgets()
                messages.put(('result', result))
            except Exception as e:
                messages.put(('error',str(e)))
        if self.workers is not None:
            try:
                self.curve_future, self.flight_future = self.workers.curves(p)
                if self.result_signal is not None:
                    self.result_signal.watch(self.curve_future, self.flight_future)
            except Exception:
                log.exception('Could not submit desktop jobs, using the local worker')
                self.workers.close()
                self.workers = None
        if self.workers is None:
            threading.Thread(target=work,daemon=True).start()
        self._queue_poll()

    def _results_available(self):
        if not self.closed and self.busy and self.poll_id is not None:
            self.root.after_cancel(self.poll_id)
            self._poll()

    def _poll_flight(self):
        if self.flight_future is None:
            return
        if self.cancel.is_set():
            self.workers.cancel()
            self.flight_future.cancel()
            self.curve_future = self.flight_future = None
            self.messages.put(('error','计算已取消'))
            return
        if self.flight_future.done():
            self.curve_future = None
            completed,self.flight_future = self.flight_future,None
            try:
                payload = completed.result()
            except Exception as error:
                self.messages.put(('error',str(error)))
            else:
                self.messages.put(('result',payload))
        elif self.curve_future is not None and self.curve_future.done():
            completed,self.curve_future = self.curve_future,None
            try:
                points = completed.result()
                if points:
                    self.messages.put(('curve_preview',points))
            except Exception:
                log.debug('Provisional chart unavailable',exc_info=True)

    def _queue_poll(self):
        if not self.closed and self.poll_id is None:
            self.poll_id = self.root.after(2 if self.busy else 16, self._poll)

    def _poll(self):
        self.poll_id = None
        self._poll_flight()
        try:
            kind,payload=self.messages.get_nowait()
            if kind=='curve_preview':
                self._queue_poll()
                if self.revision==self.run_revision and not self.cancel.is_set():
                    self._show_curve_preview(payload)
                return
            self.busy=False; self.progress.stop(); self.run_button.state(['!disabled']); self.cancel_button.state(['disabled'])
            self.progress.pack_forget()
            self.cancel_button.pack_forget()
            if kind=='result':
                from .model_sensitivity import applicable, annotate
                self.show_page('结果')
                flight = payload['flight']
                paired = self.revision==self.run_revision and applicable(payload['project'],flight)
                if paired:
                    annotate(flight,reason='pending')
                self.apply_result(payload)
                if self.revision != self.run_revision:
                    self.invalidate()
                if paired:
                    self.status.set('主曲线计算完成 · 正在比较模型敏感度')
                    self.export_button.state(['disabled'])
                    self.compare_stop = threading.Event()
                    self.compare_job = self.root.after(500,self._start_comparison)
                elif self.smoke_path:
                    self._finish_smoke()
            else:
                self._remove_curve_preview()
                self.results_banner.set('计算未完成 · 已有数据来自上次仿真')
                self.status.set(payload)
                if self.smoke_path:
                    self._smoke_failure(payload)
                    return
                elif not self.cancel.is_set():
                    messagebox.showerror('计算未完成',payload,parent=self.root)
        except queue.Empty:
            pass
        if self.closed:
            return
        self._poll_preview()
        self._poll_export()
        self._poll_comparison()
        if self.busy or self.preview_future is not None or self.export_future is not None or self.compare_future is not None:
            self._queue_poll()

    def _write_summary(self, result):
        flight = result['flight']
        assessment = flight['assessment']
        info = assessment.get('risk') or {}
        self.results_banner.set(STATUS_LABELS[flight['status']] +
            (' · 模型越界，仅作诊断' if not assessment['model_valid'] else ' · 未触发模型越界项')+
            (' · A 档落点不可靠' if flight.get('attitude_mode')=='A' else '')+
            (' · 模型敏感度提示' if assessment.get('error_flags') else '')+
            (' · 正在比较模型' if info.get('reason')=='pending' else '')+
            (' · 适用范围提示' if assessment.get('scope_flags') else '')+
            (' · 发射条件需复核' if assessment['launch_flags'] else ''))
        self.result_text.configure(state='normal'); self.result_text.delete('1.0','end')
        text = summary_text(result, include_overview=False)
        self.result_text.insert('1.0', text)
        for number, line in enumerate(text.splitlines(), 1):
            if '【超限】' in line or '【需复核】' in line or ' · 提示 · ' in line or ' · 越界 · ' in line or line.startswith(('警告 ·','不通过 ·')):
                self.result_text.tag_add('diagnostic_warning', f'{number}.0', f'{number}.end')
        self.result_text.yview_moveto(0)
        self.result_text.configure(state='disabled')

    def apply_result(self, result):
        self._stop_comparison()
        self.result=result; self.stale=False
        flight = result['flight']
        self._write_summary(result)
        for key, variable in self.result_metrics.items():
            value = flight['summary'][key]
            unit = {'apogee_m': 'm', 'flight_time_s': 's'}.get(key, 'm/s')
            variable.set(f'{value:.2f} {unit}' if value is not None else '未取得')
        self.popout_button.state(['!disabled'])
        self._clear_plots()
        self._queue_visible_plot()
        for row in self.event_tree.get_children():
            self.event_tree.delete(row)
        for e in result['flight']['events']:
            self.event_tree.insert('', 'end', values=(EVENT_LABELS[e['event']],f"{e['time_s']:.4f}",f"{e['altitude_m']:.3f}",f"{e['velocity_m_s']:.3f}"))
        a=result['analysis']
        self.structure_text.set(f"压心 {a['cp_m']*1000:.1f} mm；点火/燃尽重心 {a['cg_initial_m']*1000:.1f} / {a['cg_burnout_m']*1000:.1f} mm。\n"
                                f"结构状态详见结果页。几何壳体参考质量 {a['structure']['shell_mass_kg']*1000:.2f} g（未自动计入质量表）。")
        if self.export_future is None:
            self.export_button.state(['!disabled'])
        self.status.set('仿真完成 · '+STATUS_LABELS[flight['status']])
        self.draw_schematic()

    def _clear_plots(self):
        if self.motor_preload_job is not None:
            self.root.after_cancel(self.motor_preload_job)
            self.motor_preload_job = None
        for kind in ('flight', 'motor', 'stability','aerodynamics','calibration'):
            for child in self.plot_frames[kind].winfo_children():
                if child is not self.curve_preview:
                    child.destroy()
        self.canvases.clear()
        self.plots_built.clear()

    def _queue_visible_plot(self, event=None):
        if self.result and self.plot_job is None:
            self.plot_job = self.root.after(0, self._build_visible_plot)

    def _build_visible_plot(self):
        self.plot_job = None
        if (not self.result or not self.root.winfo_ismapped()
                or self.main_tabs.select() != str(self.simulation_tab)
                or self.sim_tabs.select() != str(self.pages['结果'])):
            return
        selected=self.plot_tabs.select()
        kind=next((k for k,v in self.plot_frames.items() if str(v)==selected),'flight')
        self._build_plot(kind)

    def _build_plot(self, kind):
        if kind not in ('flight','motor','stability','aerodynamics','calibration') or kind in self.plots_built or not self.result:
            return
        self.plots_built.add(kind)
        parent=self.plot_frames[kind]
        for child in parent.winfo_children():
            if child is not self.curve_preview:
                child.destroy()
        canvas = self._mount_plot(parent, kind)
        if kind=='flight' and self.curve_preview is not None:
            self.curve_preview.tk.call('raise', self.curve_preview._w)
        self.canvases.append(canvas)
        return canvas

    def schedule_warmup(self):
        # Let the window map before spawning background processes. Do not
        # hold back the first edit, even when the backend is still loading.
        if self.closed or self.backend_job is not None:
            return

        def when_idle():
            self.backend_job = None
            if not self.closed:
                self.warm_plot_backend()

        def after_map():
            self.backend_job = None
            if not self.closed:
                if self.root.winfo_viewable():
                    self.backend_job = self.root.after_idle(when_idle)
                else:
                    self.backend_job = self.root.after(10, after_map)

        self.backend_job = self.root.after_idle(after_map)

    def warm_plot_backend(self):
        self.backend_job = None
        if not self.closed:
            self.render_executor.submit(_warm_drawing)
            if self.workers is None:
                from .desktop_jobs import FlightWorkers, ResultSignal
                try:
                    self.workers = FlightWorkers()
                    if self.result_signal is None and hasattr(self.root.tk,'createfilehandler'):
                        self.result_signal = ResultSignal(self.root.tk,self._results_available)
                except (OSError, RuntimeError):
                    log.exception('Process workers unavailable, using the local worker')

    def _mount_plot(self, parent, kind):
        ChineseToolbar, PlotCanvas = _plot_widgets()
        on_ready = self._queue_motor_preload if parent is self.plot_frames['flight'] else None
        canvas = PlotCanvas(self.result, 'flight_combined' if kind == 'flight' else kind,
                            parent, self.render_executor, on_ready=on_ready)
        toolbar = ChineseToolbar(canvas, parent, pack_toolbar=False)
        toolbar.pack(side='bottom', fill='x')
        canvas.get_tk_widget().pack(fill='both', expand=True)
        return canvas

    def _queue_motor_preload(self, reference):
        self._remove_curve_preview()
        if self.compare_job is not None:
            self.root.after_cancel(self.compare_job)
            self.compare_job=self.root.after_idle(self._start_comparison)
        if self.motor_preload_job is not None:
            self.root.after_cancel(self.motor_preload_job)
        self.motor_preload_job = self.root.after(80, self._preload_motor, reference)

    def _preload_motor(self, reference):
        self.motor_preload_job = None
        if reference.closed or not self.result or not reference.get_tk_widget().winfo_ismapped():
            return
        view = reference._view()
        if (reference.render_future is not None or reference.resize_job is not None
                or reference.presented != view):
            self._queue_motor_preload(reference)
            return
        motor = next((canvas for canvas in self.canvases if canvas.plot_renderer.kind == 'motor'), None)
        if motor is not None:
            if motor.get_tk_widget().winfo_ismapped():
                return
            prepared = motor.request or motor.presented
            if prepared is not None and (prepared.width, prepared.height, prepared.dpi) == (view.width, view.height, view.dpi):
                return
        focused = self.root.focus_lastfor()
        if motor is None:
            motor = self._build_plot('motor')
        motor.preload(view)
        if focused is not None:
            focused.focus_set()

    def popout_plot(self):
        if not self.result:
            return
        selected=self.plot_tabs.select()
        kind=next((k for k,v in self.plot_frames.items() if str(v)==selected),'flight')
        if kind=='events':
            kind='flight'
        top=tk.Toplevel(self.root);top.title('仿真图表'+(' · 上次结果（参数已修改）' if self.stale else ''))
        top.geometry(f"{min(1200, top.winfo_screenwidth()-70)}x{min(720, top.winfo_screenheight()-90)}")
        top.configure(bg=ui.PANEL)
        self._mount_plot(top, kind)

    def export(self):
        if not self.result or self.stale or self.busy or self.compare_stop is not None or self.export_future is not None:
            return
        folder=filedialog.askdirectory(title='选择报告保存位置（将新建本次报告子目录）',parent=self.root)
        if folder:
            from datetime import datetime
            target=Path(folder)/('火箭仿真报告_'+datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
            self._start_report(target)

    def _start_report(self, target):
        self.export_button.state(['disabled'])
        self.status.set('正在生成报告…')
        self.export_future = self.render_executor.submit(export_report, self.result, target)
        self._queue_poll()

    def _poll_export(self):
        if self.export_future is None or not self.export_future.done():
            return
        completed, self.export_future = self.export_future, None
        if self.result and not self.stale and not self.busy and self.compare_stop is None:
            self.export_button.state(['!disabled'])
        if self.smoke_path:
            try:
                completed.result()
            except Exception as error:
                self._smoke_failure(str(error))
            else:
                self._capture_smoke_views()
            return
        path = self._guard(completed.result)
        if path:
            self.status.set('报告已导出：' + str(path))
            messagebox.showinfo('报告已导出', str(path) + '\n用浏览器打开 report.html，可打印为 PDF。', parent=self.root)

    def _close(self):
        if self.closed:
            return
        if not self.smoke_path and not self._confirm_discard():
            return
        self.closed = True
        self._stop_comparison()
        if self.result_signal is not None:
            self.result_signal.close()
            self.result_signal = None
        if self.workers is not None:
            self.workers.close()
        self.cancel.set()
        for window in self.analysis_windows:
            if not window.closed:window.close()
        if self.dispersion_window is not None:
            self.dispersion_window.close()
        if self.calibration_window is not None:
            self.calibration_window.close()
        for job in (self.poll_id, self.preview_job, self.layout_job, self.plot_job,
                    self.motor_preload_job, self.repaint_job, self.schematic_job,
                    self.focus_job, self.backend_job):
            if job is not None:
                self.root.after_cancel(job)
        if self.resize_bindtag is not None:
            self.root.unbind_class(self.resize_bindtag, '<Configure>')
            self.root.deletecommand(self.resize_callback)
        for variable in self.variables.values():
            for modes, callback in variable.trace_info():
                variable.trace_remove(modes, callback)
        self.root.destroy()
        self.variables.clear()
        self.result_metrics.clear()
        for name, value in tuple(vars(self).items()):
            if isinstance(value, tk.Variable):
                setattr(self, name, None)
        self.icons.clear()
        self.brand_logo=None
        self.root.nebula_tab_surfaces.clear()
        self.root.nebula_fonts.clear()
        self.preview_executor.shutdown(wait=False, cancel_futures=True)
        # Plot widgets cancel their obsolete drawing jobs on destruction.
        # Explicitly requested report/SVG saves must still finish after exit.
        self.render_executor.shutdown(wait=False)

    def start_smoke_test(self, path, screenshots=True):
        self.smoke_path=Path(path)
        self.smoke_path.mkdir(parents=True, exist_ok=True)
        self.smoke_screenshots = screenshots
        def mark_window_ready():
            if self.root.winfo_viewable() and float(self.root.attributes('-alpha')) >= .99:
                self.smoke_window_ready_at = monotonic()
            else:
                self.root.after(5, mark_window_ready)
        self.root.after_idle(mark_window_ready)
        if screenshots:
            self.root.after(720, self._capture_opening_view)
        self.root.after(1050 if screenshots else 80, self.run)

    def _capture_opening_view(self):
        self.smoke_path.mkdir(parents=True, exist_ok=True)
        self._capture_window(self.smoke_path/'app-overview.png')

    def _capture_window(self, path):
        from PIL import ImageGrab

        self.root.update_idletasks()
        self.repaint_window()
        # Let Tk handle the Expose events from the redraw before grabbing.
        self.root.update()
        if sys.platform == 'win32':
            import ctypes
            ctypes.windll.dwmapi.DwmFlush()
        x, y = self.root.winfo_rootx(), self.root.winfo_rooty()
        box = (x, y, x + self.root.winfo_width(), y + self.root.winfo_height())
        ImageGrab.grab(bbox=box, include_layered_windows=True).save(path)

    def _finish_smoke(self):
        kinds = ('flight', 'motor', 'stability', 'aerodynamics')
        self.smoke_plots = []
        deadline = monotonic() + 25

        def wait_for_plot(kind, exporting=False):
            renderer_kind = 'flight_combined' if kind == 'flight' else kind
            canvas = next((item for item in self.canvases
                           if item.plot_renderer.kind == renderer_kind), None)
            ready = (canvas is not None and canvas.get_tk_widget().winfo_ismapped()
                     and self.plot_tabs.select() == str(self.plot_frames[kind])
                     and canvas.presented is not None and canvas.presented == canvas._view())
            if ready and exporting:
                canvas.save_plot(self.smoke_path / 'curve.svg', 'svg')
                self._start_report(self.smoke_path / 'report')
            elif ready:
                self.smoke_plots.append(kind)
                if len(self.smoke_plots) < len(kinds):
                    next_kind = kinds[len(self.smoke_plots)]
                    self.plot_tabs.select(self.plot_frames[next_kind])
                    self.root.after(25, wait_for_plot, next_kind)
                else:
                    self.plot_tabs.select(self.plot_frames['flight'])
                    self.root.after(25, wait_for_plot, 'flight', True)
            elif monotonic() >= deadline:
                self._smoke_failure(f'Plot did not render: {kind}')
            else:
                self.root.after(25, wait_for_plot, kind, exporting)

        self.plot_tabs.select(self.plot_frames['flight'])
        self.root.after(25, wait_for_plot, 'flight')

    def _smoke_failure(self, message):
        self.smoke_path.mkdir(parents=True, exist_ok=True)
        (self.smoke_path / 'error.txt').write_text(message, encoding='utf-8')
        self._close()

    def _capture_smoke_views(self):
        d = self.smoke_path
        def finish():
            snapshot = {'ok': True, 'application': APP_NAME, 'title': self.root.title(), 'plots': self.smoke_plots, 'summary': self.result['flight']['summary'],
                        'window_ready_at': getattr(self, 'smoke_window_ready_at', None),
                        'status': self.result['flight']['status']}
            (d / 'smoke.json').write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding='utf-8')
            self._close()

        if not self.smoke_screenshots:
            finish()
            return

        def capture(name):
            self._capture_window(d/f'app-{name}.png')

        def compact():
            width, height = self.root.minsize()
            self.root.geometry(f'{width}x{height}')
            self.show_page('概览')

        views = [('results', lambda: self.show_page('结果')),
                 ('inspector', lambda: self.open_component('fins')), ('design', lambda: self.show_page('概览')),
                 ('motor', lambda: self.show_page('发动机')),
                 ('compact', compact)]

        def next_view(index):
            if index == len(views):
                finish()
                return
            name, display = views[index]
            display()
            self.root.after(300, lambda: capture_then_advance(name, index))

        def capture_then_advance(name, index):
            capture(name)
            next_view(index + 1)

        next_view(0)
