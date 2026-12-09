"""Height-record import, one-parameter calibration and traceable comparison."""
import copy
from concurrent.futures import ThreadPoolExecutor
import queue
import threading
import tkinter as tk
from tkinter import ttk,filedialog,messagebox

from .calibration import fit_drag_scale,project_signature
from .measurements import inspect_csv,read_altimeter,align_altimeter,choose_column,TIME_ALIASES,HEIGHT_ALIASES
from .project import ProjectError
from .report import export_report,summary_text


class CalibrationWindow:
    def __init__(self,app):
        self.app=app
        self.window=tk.Toplevel(app.root)
        self.window.title('实飞标定 · Cd有效 = k × Cd模型')
        self.window.geometry(f'{min(1240,app.root.winfo_screenwidth()-60)}x{min(820,app.root.winfo_screenheight()-100)}')
        self.window.minsize(900,650)
        self.window.protocol('WM_DELETE_WINDOW',self.close)
        self.executor=ThreadPoolExecutor(max_workers=1,thread_name_prefix='calibration')
        self.messages=queue.Queue();self.cancel=threading.Event()
        self.future=self.export_future=self.poll_id=None
        self.result=None;self.closed=False;self.path=None;self.record=None;self.canvases=[]
        self.source_signature=None
        shell=ttk.Frame(self.window,padding=12);shell.pack(fill='both',expand=True)
        panes=ttk.Panedwindow(shell,orient='horizontal');panes.pack(fill='both',expand=True)
        left=ttk.Frame(panes,width=340,padding=(0,0,12,0));right=ttk.Frame(panes)
        panes.add(left,weight=0);panes.add(right,weight=1)
        ttk.Label(left,text='高度计记录与标定',style='PanelTitle.TLabel').pack(anchor='w',pady=(0,8))
        ttk.Button(left,text='导入高度计 CSV',command=self.browse).pack(fill='x')
        self.file_label=tk.StringVar(value='支持 UTF-8 / GB18030、逗号 / 制表符 / 分号')
        ttk.Label(left,textvariable=self.file_label,wraplength=330,style='Subtitle.TLabel').pack(anchor='w',pady=8)
        form=ttk.Frame(left);form.pack(fill='x');form.columnconfigure(1,weight=1)
        self.variables={};self.widgets={}
        def field(key,label,value='',choices=None):
            row=len(self.variables);variable=tk.StringVar(value=value)
            ttk.Label(form,text=label).grid(row=row,column=0,sticky='w',pady=4,padx=(0,8))
            widget=(ttk.Combobox(form,textvariable=variable,values=choices,state='readonly',width=18)
                    if choices else ttk.Entry(form,textvariable=variable,width=19))
            widget.grid(row=row,column=1,sticky='ew',pady=4)
            self.variables[key]=variable;self.widgets[key]=widget
        field('time_column','时间列','自动选择',['自动选择'])
        field('altitude_column','高度列','自动选择',['自动选择'])
        field('time_unit','时间单位','auto',['auto','s','ms'])
        field('altitude_unit','高度单位','auto',['auto','m','ft','cm'])
        field('launch_time','点火时间 / s（空=自动）')
        field('altitude_offset','地面基准 / m（空=自动）')
        field('median_window','中值窗口（奇数）','5')
        field('method','拟合方法','最高点 Brent',['最高点 Brent','加权上升曲线'])
        field('k_min','k 下限','0.05');field('k_max','k 上限','5')
        ttk.Button(left,text='预览起飞与最高点识别',command=self.preview).pack(fill='x',pady=(8,4))
        ttk.Label(left,text='自动起飞时刻可手动覆盖，时间不会按最高点对齐。曲线拟合的动力段权重为1，滑行段为4。',
                  wraplength=325,style='Subtitle.TLabel').pack(anchor='w',pady=5)
        actions=ttk.Frame(left);actions.pack(fill='x',pady=5)
        self.run_button=ttk.Button(actions,text='标定 k',command=self.run,style='Primary.TButton');self.run_button.pack(side='left',expand=True,fill='x')
        self.cancel_button=ttk.Button(actions,text='取消计算',command=self.cancel.set,state='disabled');self.cancel_button.pack(side='left',padx=(6,0))
        self.apply_button=ttk.Button(left,text='应用 k 与记录至当前项目',command=self.apply,state='disabled');self.apply_button.pack(fill='x',pady=4)
        self.export_button=ttk.Button(left,text='导出实飞对比报告',command=self.export,state='disabled');self.export_button.pack(fill='x',pady=4)
        ttk.Label(left,text='请先称重，并使用采集卡实测推力。单次拟合会吸收质量、推力、时钟及气压误差；请用其他飞行验证。',
                  wraplength=325,style='Subtitle.TLabel').pack(anchor='w',pady=8)
        self.tabs=ttk.Notebook(right);self.tabs.pack(fill='both',expand=True)
        self.chart=ttk.Frame(self.tabs);self.details=tk.Text(self.tabs,wrap='word',width=42,font=(app.font,10),state='disabled')
        self.tabs.add(self.chart,text='实测与仿真');self.tabs.add(self.details,text='拟合信息与记录')
        self.status=tk.StringVar(value='选择文件后可先预览自动识别结果')
        ttk.Label(shell,textvariable=self.status,wraplength=1100,style='Subtitle.TLabel').pack(fill='x',pady=(8,0))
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
            restored={'time_unit':self.record.get('time_unit','auto'),
                      'altitude_unit':self.record.get('altitude_unit','auto'),
                      'launch_time':processed.get('launch_time_s',''),
                      'altitude_offset':processed.get('altitude_offset_m',''),
                      'median_window':processed.get('filter_window',5),
                      'method':'加权上升曲线' if saved.get('method')=='curve' else '最高点 Brent'}
            bounds=saved.get('k_bounds')
            if isinstance(bounds,list) and len(bounds)==2:
                restored.update(k_min=bounds[0],k_max=bounds[1])
            for key,value in restored.items():
                self.variables[key].set(str(value))

    def lift(self):
        self.window.lift()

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
                                  time_unit=values['time_unit'],altitude_unit=values['altitude_unit'])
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
                     method='curve' if self.variables['method'].get()=='加权上升曲线' else 'apogee',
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
                        f"上升段 RMSE {rmse}；结果尚未应用到主项目")

    def apply(self):
        if self.result is None:
            return
        if self.app.busy:
            messagebox.showinfo('请稍候','主窗口正在计算，请完成后应用标定。',parent=self.window);return
        try:
            if project_signature(self.app.get_project()) != self.source_signature:
                raise ProjectError('主项目参数已改变，请用当前参数重新标定后应用')
            self.app.load_into_form(copy.deepcopy(self.result['project']))
            self.app.apply_result(copy.deepcopy(self.result))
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
        self.executor.shutdown(wait=False,cancel_futures=True)
        self.app.calibration_window=None
