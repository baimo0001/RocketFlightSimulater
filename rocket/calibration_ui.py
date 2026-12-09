"""Height-record import, one-parameter calibration and traceable comparison."""
import copy
from concurrent.futures import ThreadPoolExecutor
import queue
import threading
import tkinter as tk
from tkinter import ttk,filedialog,messagebox
import sys

from .calibration import fit_drag_scale,project_signature
from .measurements import inspect_csv,read_altimeter,align_altimeter,choose_column,TIME_ALIASES,HEIGHT_ALIASES
from .project import ProjectError
from .report import export_report,summary_text
from . import ui_style as ui


TIME_UNITS={'auto':'自动识别','s':'秒（s）','ms':'毫秒（ms）'}
HEIGHT_UNITS={'auto':'自动识别','m':'米（m）','ft':'英尺（ft）','cm':'厘米（cm）'}
FIT_METHODS={'apogee':'最高点拟合','curve':'加权曲线拟合'}


def _unit_code(value, labels):
    return next((code for code,label in labels.items() if label==value),value)


class CalibrationWindow:
    def __init__(self,app):
        self.app=app
        self.window=tk.Toplevel(app.root)
        self.window.title('实飞标定')
        self.window.configure(background=ui.BG)
        width,height=min(1240,app.root.winfo_screenwidth()-60),min(820,app.root.winfo_screenheight()-100)
        self.window.geometry(f'{width}x{height}')
        self.window.minsize(min(820,width),min(540,height))
        self.window.protocol('WM_DELETE_WINDOW',self.close)
        self.executor=ThreadPoolExecutor(max_workers=1,thread_name_prefix='calibration')
        self.messages=queue.Queue();self.cancel=threading.Event()
        self.future=self.export_future=self.poll_id=None
        self.result=None;self.closed=False;self.path=None;self.record=None;self.canvases=[];self.scrollers={}
        self.source_signature=None
        shell=ttk.Frame(self.window,padding=16,style='Shell.TFrame');shell.pack(fill='both',expand=True)
        header=ttk.Frame(shell,style='Shell.TFrame');header.pack(fill='x',pady=(0,12))
        ttk.Label(header,text='实飞标定',style='Brand.TLabel').pack(side='left')
        ttk.Label(header,text='有效阻力系数 = k × 模型阻力系数',style='Shell.TLabel').pack(side='right')
        files=ttk.Frame(shell,style='Shell.TFrame');files.pack(fill='x',pady=(0,12))
        ttk.Button(files,text='导入高度计记录…',command=self.browse).pack(side='left',padx=(0,12))
        self.file_label=tk.StringVar(value='选择 CSV 文件，核对时间与高度列')
        source=ttk.Label(files,textvariable=self.file_label,style='Shell.TLabel',wraplength=700)
        source.pack(side='left',fill='x',expand=True)
        source.bind('<Configure>',lambda e:source.configure(wraplength=max(100,e.width)))
        panes=ttk.Panedwindow(shell,orient='horizontal');panes.pack(fill='both',expand=True)
        left=ttk.Frame(panes,width=390,padding=(0,0,12,0));right=ttk.Frame(panes)
        panes.add(left,weight=0);panes.add(right,weight=1)
        actions=ttk.Frame(left);actions.pack(side='bottom',fill='x',pady=(12,0))
        ttk.Label(actions,text='先称重并导入实测推力，再标定 k；用另一次飞行检验预测。',
                  wraplength=360,style='Subtitle.TLabel').pack(fill='x',pady=(0,8))
        self.apply_button=ttk.Button(actions,text='应用到当前项目',command=self.apply,state='disabled')
        self.apply_button.pack(side='bottom',fill='x',pady=(8,0))
        run_row=ttk.Frame(actions);run_row.pack(fill='x')
        self.run_button=ttk.Button(run_row,text='开始标定',command=self.run,style='Primary.TButton')
        self.run_button.pack(side='left',expand=True,fill='x')
        self.cancel_button=ttk.Button(run_row,text='取消计算',command=self.cancel.set,state='disabled')
        self.cancel_button.pack(side='left',padx=(8,0))
        self.control_tabs=ttk.Notebook(left);self.control_tabs.pack(fill='both',expand=True)
        self.control_tabs.enable_traversal()
        record_page,fit_page=ttk.Frame(self.control_tabs),ttk.Frame(self.control_tabs)
        self.control_tabs.add(record_page,text='记录与对齐');self.control_tabs.add(fit_page,text='拟合设置')
        form=self._scroll_form(record_page);fit_form=self._scroll_form(fit_page)
        self.variables={};self.widgets={}
        def field(key,label,value='',choices=None,parent=form):
            variable=tk.StringVar(value=value)
            caption=ttk.Label(parent,text=label)
            widget=(ttk.Combobox(parent,textvariable=variable,values=choices,state='readonly',width=18)
                    if choices else ttk.Entry(parent,textvariable=variable,width=19))
            ui.form_row(parent,caption,widget)
            widget.bind('<FocusIn>',self._reveal_field)
            self.variables[key]=variable;self.widgets[key]=widget
        field('time_column','时间列','自动选择',['自动选择'])
        field('altitude_column','高度列','自动选择',['自动选择'])
        field('time_unit','时间单位',TIME_UNITS['auto'],list(TIME_UNITS.values()))
        field('altitude_unit','高度单位',HEIGHT_UNITS['auto'],list(HEIGHT_UNITS.values()))
        field('launch_time','点火时间 / s（留空自动识别）')
        field('altitude_offset','地面基准 / m（留空自动识别）')
        field('median_window','中值滤波窗口（1～51，奇数）','5')
        field('method','拟合方法',FIT_METHODS['apogee'],list(FIT_METHODS.values()),parent=fit_form)
        field('k_min','阻力倍率 k 下限','0.05',parent=fit_form)
        field('k_max','阻力倍率 k 上限','5',parent=fit_form)
        ttk.Label(fit_form,text='最高点拟合采用 Brent 求根；曲线拟合按动力段 1、滑行段 4 加权。只调整 k，不改变质量或推力。',
                  wraplength=330,style='Subtitle.TLabel').grid(row=8,column=0,columnspan=2,sticky='ew',pady=12)
        ttk.Button(left,text='检查起飞与最高点',command=self.preview).pack(fill='x',pady=(8,0))
        right_actions=ttk.Frame(right);right_actions.pack(side='bottom',fill='x',pady=(8,0))
        self.export_button=ttk.Button(right_actions,text='导出对比报告…',command=self.export,state='disabled')
        self.export_button.pack(side='right')
        self.tabs=ttk.Notebook(right);self.tabs.pack(fill='both',expand=True)
        self.tabs.enable_traversal()
        self.chart=ttk.Frame(self.tabs)
        detail_page=ttk.Frame(self.tabs)
        self.details=tk.Text(detail_page,wrap='word',width=42,font=ui.BODY_FONT,state='disabled',
                             background=ui.INPUT,foreground=ui.TEXT,relief='flat',padx=16,pady=12,spacing3=5)
        detail_bar=ttk.Scrollbar(detail_page,command=self.details.yview);detail_bar.pack(side='right',fill='y')
        self.details.configure(yscrollcommand=detail_bar.set);self.details.pack(fill='both',expand=True)
        self.tabs.add(self.chart,text='曲线对比');self.tabs.add(detail_page,text='标定摘要')
        self.status=tk.StringVar(value='选择文件后可先预览自动识别结果')
        status=ttk.Label(shell,textvariable=self.status,wraplength=1100,style='Shell.TLabel')
        status.pack(fill='x',pady=(12,0))
        status.bind('<Configure>',lambda e:status.configure(wraplength=max(100,e.width)))
        self.window.bind('<MouseWheel>',self._scroll_wheel)
        self.window.bind('<Escape>',lambda e:self.close())
        saved=app.project.get('flight_calibration',{})
        if isinstance(saved,dict) and isinstance(saved.get('raw_record'),dict):
            self.record=copy.deepcopy(saved['raw_record'])
            self.file_label.set('已载入项目保存的原始记录：'+self.record['source_name'])
            for key in ('time_column','altitude_column'):
                value=self.record.get(key)
                if value:
                    self.widgets[key].configure(values=['自动选择',value])
                    self.variables[key].set(value)
            processed=saved.get('record',{})
            restored={'time_unit':TIME_UNITS.get(self.record.get('time_unit'),TIME_UNITS['auto']),
                      'altitude_unit':HEIGHT_UNITS.get(self.record.get('altitude_unit'),HEIGHT_UNITS['auto']),
                      'launch_time':processed.get('launch_time_s',''),
                      'altitude_offset':processed.get('altitude_offset_m',''),
                      'median_window':processed.get('filter_window',5),
                      'method':FIT_METHODS.get(saved.get('method'),FIT_METHODS['apogee'])}
            bounds=saved.get('k_bounds')
            if isinstance(bounds,list) and len(bounds)==2:
                restored.update(k_min=bounds[0],k_max=bounds[1])
            for key,value in restored.items():
                self.variables[key].set(str(value))

    def lift(self):
        self.window.lift()

    def _scroll_form(self,parent):
        canvas=tk.Canvas(parent,background=ui.PANEL,highlightthickness=0,yscrollincrement=16)
        bar=ttk.Scrollbar(parent,command=canvas.yview);bar.pack(side='right',fill='y')
        canvas.pack(side='left',fill='both',expand=True);canvas.configure(yscrollcommand=bar.set)
        content=ttk.Frame(canvas,padding=(12,8,12,12))
        item=canvas.create_window(0,0,anchor='nw',window=content)
        canvas.bind('<Configure>',lambda e:canvas.itemconfigure(item,width=e.width))
        content.bind('<Configure>',lambda e:canvas.configure(scrollregion=canvas.bbox(item)))
        self.scrollers[content]=canvas
        return content

    def _scroll_wheel(self,event):
        node=event.widget
        while node is not self.window:
            if node in self.scrollers:
                step=int(event.delta) if sys.platform=='darwin' else int(event.delta/120)
                self.scrollers[node].yview_scroll(-step,'units');return 'break'
            node=node.master

    def _reveal_field(self,event):
        widget=event.widget;content=widget.master;canvas=self.scrollers[content]
        top=widget.winfo_y();bottom=top+widget.winfo_height();visible=canvas.canvasy(0)
        if top<visible:
            canvas.yview_moveto(max(0,top-16)/max(1,content.winfo_height()))
        elif bottom>visible+canvas.winfo_height():
            canvas.yview_moveto((bottom-canvas.winfo_height()+16)/max(1,content.winfo_height()))

    def browse(self):
        if self.future is not None:
            return
        path=filedialog.askopenfilename(parent=self.window,filetypes=[('高度计 CSV','*.csv *.tsv *.txt'),('所有文件','*')])
        if path:
            self.load_path(path)

    def load_path(self,path):
        try:
            data=inspect_csv(path)
            self.path=path;self.record=None
            for key,aliases in [('time_column',TIME_ALIASES),('altitude_column',HEIGHT_ALIASES)]:
                self.widgets[key].configure(values=['自动选择']+data['columns'])
                try:
                    self.variables[key].set(choose_column(data['columns'],None,aliases,key))
                except ProjectError:
                    self.variables[key].set('自动选择')
            self.file_label.set(f"{data['source_name']} · {len(data['rows'])} 点 · {data['encoding']}")
            self.status.set('记录已载入，请核对列、单位和滤波窗口')
        except Exception as exc:
            messagebox.showerror('记录导入失败',str(exc),parent=self.window)

    def _record(self):
        if self.path:
            values={key:var.get() for key,var in self.variables.items()}
            return read_altimeter(self.path,time_column=None if values['time_column']=='自动选择' else values['time_column'],
                                  altitude_column=None if values['altitude_column']=='自动选择' else values['altitude_column'],
                                  time_unit=_unit_code(values['time_unit'],TIME_UNITS),
                                  altitude_unit=_unit_code(values['altitude_unit'],HEIGHT_UNITS))
        if self.record:
            return copy.deepcopy(self.record)
        raise ProjectError('请先导入高度计记录')

    def _settings(self):
        try:
            number=lambda key:float(self.variables[key].get()) if self.variables[key].get().strip() else None
            return dict(launch_time_s=number('launch_time'),altitude_offset_m=number('altitude_offset'),
                        filter_window=int(self.variables['median_window'].get()))
        except ValueError as exc:
            raise ProjectError('时间、高度基准和中值窗口需要有效数值') from exc

    def preview(self):
        try:
            record=align_altimeter(self._record(),**self._settings())
            self.status.set(f"识别起飞：{record['detected_launch_time_s']:.3f} s；采用点火时刻：{record['launch_time_s']:.3f} s；"
                            f"地面基准：{record['altitude_offset_m']:.3f} m；滤波最高点：{record['measured_apogee_m']:.3f} m")
        except Exception as exc:
            messagebox.showerror('识别未完成',str(exc),parent=self.window)

    def run(self):
        if self.future is not None:
            return
        try:
            project=self.app.get_project();record=self._record();settings=self._settings()
            bounds=(float(self.variables['k_min'].get()),float(self.variables['k_max'].get()))
        except Exception as exc:
            messagebox.showerror('标定输入错误',str(exc),parent=self.window);return
        self.source_signature=project_signature(project)
        self.cancel.clear();self.result=None
        self.run_button.state(['disabled']);self.cancel_button.state(['!disabled'])
        self.apply_button.state(['disabled']);self.export_button.state(['disabled'])
        messages=self.messages
        self.future=self.executor.submit(fit_drag_scale,project,record,k_bounds=bounds,cancel=self.cancel,
                     method='curve' if self.variables['method'].get() in (FIT_METHODS['curve'],'加权上升曲线') else 'apogee',
                     progress=lambda count,k,height:messages.put((count,k,height)),**settings)
        self.status.set('正在标定全局 k；当前项目的阻力模型保持所选模式')
        self._queue_poll()

    def _queue_poll(self):
        if not self.closed and self.poll_id is None:
            self.poll_id=self.window.after(40,self._poll)

    def _poll(self):
        self.poll_id=None
        if self.closed:
            return
        try:
            while True:
                count,k,height=self.messages.get_nowait()
                self.status.set(f'第 {count} 次计算 · k={k:.5g} · 最高点 {height:.3f} m')
        except queue.Empty:
            pass
        if self.future is not None and self.future.done():
            future,self.future=self.future,None
            self.run_button.state(['!disabled']);self.cancel_button.state(['disabled'])
            try:
                self.show_result(future.result())
            except Exception as exc:
                self.status.set(str(exc))
                if not self.cancel.is_set():
                    messagebox.showerror('标定未完成',str(exc),parent=self.window)
        if self.export_future is not None and self.export_future.done():
            future,self.export_future=self.export_future,None
            self.export_button.state(['!disabled'])
            try:
                self.status.set('报告已导出：'+str(future.result()))
            except Exception as exc:
                messagebox.showerror('报告导出失败',str(exc),parent=self.window)
        if self.future is not None or self.export_future is not None:
            self._queue_poll()

    def show_result(self,result):
        from .plot_view import PlotCanvas,ChineseToolbar
        self.result=result
        for child in self.chart.winfo_children():
            child.destroy()
        canvas=PlotCanvas(result,'calibration',self.chart,self.app.render_executor)
        canvas.get_tk_widget().pack(fill='both',expand=True)
        toolbar=ChineseToolbar(canvas,self.chart,pack_toolbar=False);toolbar.pack(fill='x')
        self.canvases=[canvas]
        self.details.configure(state='normal');self.details.delete('1.0','end')
        self.details.insert('1.0',summary_text(result));self.details.configure(state='disabled')
        self.apply_button.state(['!disabled']);self.export_button.state(['!disabled'])
        info=result['calibration'];metrics=info['metrics']
        rmse='无重叠样本' if metrics['ascent_rmse_m'] is None else f"{metrics['ascent_rmse_m']:.4g} m"
        self.status.set(f"k={info['fitted_k']:.6g} · 最高点残差 {metrics['apogee_difference_m']:.4g} m · "
                        f"上升段均方根误差 {rmse}；结果尚未应用到主项目")

    def apply(self):
        if self.result is None:
            return
        if self.app.busy:
            messagebox.showinfo('请稍候','主窗口正在计算，请完成后应用标定。',parent=self.window);return
        try:
            current=self.app.get_project()
            if project_signature(current) != self.source_signature:
                raise ProjectError('主项目参数已改变，请用当前参数重新标定后应用')
            applied=copy.deepcopy(self.result)
            applied['project']['montecarlo']=copy.deepcopy(current.get('montecarlo',{}))
            self.app.load_into_form(applied['project'])
            self.app.apply_result(applied)
            self.app.dirty=True;self.app._update_title();self.app.show_page('结果')
            self.app.plot_tabs.select(self.app.plot_frames['calibration'])
            self.app._queue_visible_plot()
            self.status.set('已应用 k 与原始记录；请在主窗口保存项目')
        except Exception as exc:
            messagebox.showerror('无法应用标定',str(exc),parent=self.window)

    def export(self):
        if self.result is None or self.export_future is not None:
            return
        target=filedialog.askdirectory(parent=self.window,title='导出实飞对比报告')
        if target:
            self.export_button.state(['disabled'])
            self.export_future=self.app.render_executor.submit(export_report,copy.deepcopy(self.result),target)
            self._queue_poll()

    def close(self):
        if self.closed:
            return
        self.closed=True;self.cancel.set()
        if self.poll_id is not None:
            self.window.after_cancel(self.poll_id)
        self.window.destroy();self.canvases.clear()
        self.scrollers.clear()
        self.executor.shutdown(wait=False,cancel_futures=True)
        self.app.calibration_window=None
        self.variables.clear();self.widgets.clear()
        for name,value in tuple(vars(self).items()):
            if isinstance(value,(tk.Variable,tk.Misc)):
                setattr(self,name,None)
        self.app=None
