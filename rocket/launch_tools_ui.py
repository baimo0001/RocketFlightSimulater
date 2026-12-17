"""Field-rule editor and asynchronous wind/ORK analysis windows."""
import copy
import json
import threading
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from . import ui_style as ui
from .project import ProjectError
from .launch_rules import METRICS, validate_profile, migrate_profile, display_notice


def edit_site_rules(app):
    window=tk.Toplevel(app.root);window.title('场地规则档案');window.geometry('1050x650')
    profile=migrate_profile(app.get_project()['site_rules'])
    name=tk.StringVar(value=profile['name'])
    top=ttk.Frame(window,padding=12);top.pack(fill='x')
    ttk.Label(top,text='档案名称').pack(side='left')
    ttk.Entry(top,textvariable=name,width=32).pack(side='left',padx=8)
    notice=tk.StringVar(value=display_notice(profile['notice']))
    ttk.Label(window,textvariable=notice,wraplength=950,style='Subtitle.TLabel').pack(fill='x',padx=12)
    table=ttk.Treeview(window,columns=('category','metric','operator','threshold','severity','enabled'),show='headings')
    for key,label,width in [('category','类别',70),('metric','指标',300),('operator','比较',60),('threshold','阈值',120),('severity','等级',120),('enabled','启用',60)]:
        table.heading(key,text=label);table.column(key,width=width)
    bar=ttk.Scrollbar(window,command=table.yview);bar.pack(side='right',fill='y');table.configure(yscrollcommand=bar.set)
    table.pack(fill='both',expand=True,padx=12,pady=8)
    detail=tk.StringVar();ttk.Label(window,textvariable=detail,wraplength=950).pack(fill='x',padx=12,pady=8)
    def refresh():
        table.delete(*table.get_children())
        for i,row in enumerate(profile['rules']):
            table.insert('', 'end',iid=str(i),values=('安全检查' if row['category']=='safety' else '适用范围',METRICS[row['metric']][0],row['operator'],row['threshold'],'提示' if row['severity']=='warning' else '越界','是' if row['enabled'] else '否'))
    def selected(event=None):
        if table.selection():
            row=profile['rules'][int(table.selection()[0])];detail.set(row['message']+' · '+row.get('source','').replace(
                '模型适用范围提示，不参与误差预警统计','模型适用范围提示，独立于模型敏感度'))
    table.bind('<<TreeviewSelect>>',selected)
    def edit(event=None):
        if not table.selection():return
        index=int(table.selection()[0]);row=profile['rules'][index]
        dialog=tk.Toplevel(window);dialog.title('编辑规则');dialog.transient(window)
        fields={}
        for number,key in enumerate(('operator','threshold','severity','message')):
            label={'operator':'比较符','threshold':'阈值','severity':'等级','message':'提示文案'}[key]
            ttk.Label(dialog,text=label).grid(row=number,column=0,sticky='w',padx=12,pady=8)
            value={'warning':'提示','fail':'越界'}[row[key]] if key=='severity' else str(row[key])
            variable=tk.StringVar(value=value);fields[key]=variable
            if key in ('operator','severity'):
                control=ttk.Combobox(dialog,textvariable=variable,values=['<','<=','>','>='] if key=='operator' else ['提示','越界'],state='readonly')
            else:control=ttk.Entry(dialog,textvariable=variable,width=48)
            control.grid(row=number,column=1,sticky='ew',padx=12,pady=8)
        enabled=tk.BooleanVar(value=row['enabled']);ttk.Checkbutton(dialog,text='启用规则',variable=enabled).grid(row=4,column=1,sticky='w')
        def commit():
            try:
                changed={**row,**{k:v.get() for k,v in fields.items()},'enabled':enabled.get()}
                changed['severity']={'提示':'warning','越界':'fail'}[changed['severity']]
                changed['threshold']=float(changed['threshold'])
                candidate=copy.deepcopy(profile);candidate['rules'][index]=changed;validate_profile(candidate)
                profile['rules'][index]=changed;refresh();dialog.destroy()
            except (ValueError,ProjectError) as error:messagebox.showerror('规则无效',str(error),parent=dialog)
        ttk.Button(dialog,text='保存规则',command=commit,style='Primary.TButton').grid(row=5,column=1,padx=12,pady=12,sticky='e')
    table.bind('<Double-1>',edit)
    actions=ttk.Frame(window,padding=12);actions.pack(fill='x')
    def load():
        path=filedialog.askopenfilename(parent=window,filetypes=[('场地规则','*.json')])
        if path:
            try:
                loaded=migrate_profile(validate_profile(json.loads(Path(path).read_text(encoding='utf-8-sig'))))
                profile.clear();profile.update(loaded);name.set(profile['name']);notice.set(display_notice(profile['notice']));refresh()
            except (OSError,ValueError,ProjectError) as error:messagebox.showerror('载入失败',str(error),parent=window)
    def save():
        profile['name']=name.get()
        try:validate_profile(profile)
        except ProjectError as error:messagebox.showerror('规则无效',str(error),parent=window);return
        path=filedialog.asksaveasfilename(parent=window,defaultextension='.json',filetypes=[('场地规则','*.json')])
        if path:
            try:Path(path).write_text(json.dumps(profile,ensure_ascii=False,indent=2),encoding='utf-8')
            except OSError as error:messagebox.showerror('保存失败',str(error),parent=window)
    def apply():
        if app.busy:messagebox.showinfo('请稍候','仿真完成后可应用规则',parent=window);return
        try:
            profile['name']=name.get();app.project['site_rules']=validate_profile(profile);app.invalidate();window.destroy()
        except ProjectError as error:messagebox.showerror('规则无效',str(error),parent=window)
    for label,command in [('编辑选中规则',edit),('载入档案',load),('保存档案',save),('应用到项目',apply)]:
        ttk.Button(actions,text=label,command=command).pack(side='left',padx=5)
    refresh()
    return window


class AnalysisWindow:
    def __init__(self, app, mode):
        self.app,self.mode=app,mode
        self.window=tk.Toplevel(app.root);self.window.title('风速扫描' if mode=='wind' else 'ORK离线对照')
        self.window.geometry('1150x760');self.result=None;self.canvas=None;self.future=None;self.closed=False
        self.cancel=threading.Event();self.executor=ThreadPoolExecutor(max_workers=1)
        self.poll_job=None;self.export_job=None;self.export_future=None
        controls=ttk.Frame(self.window,padding=12);controls.pack(fill='x')
        self.settings={}
        if mode=='wind':
            for key,label,value in [('upper_m_s','风速上限 / m/s',12),('step_m_s','步长 / m/s',1),('tolerance_m_s','细化精度 / m/s',.05),('workers','进程数',0)]:
                ttk.Label(controls,text=label).pack(side='left',padx=(8,3));v=tk.StringVar(value=str(value));self.settings[key]=v
                ttk.Entry(controls,textvariable=v,width=6).pack(side='left')
        self.run_button=ttk.Button(controls,text='运行扫描' if mode=='wind' else '一键对照',command=self.run,style='Primary.TButton');self.run_button.pack(side='right')
        self.status=tk.StringVar(value='采用当前项目与场地规则，扫描使用B档、关闭阵风' if mode=='wind' else '使用ORK中保存的仿真时序')
        ttk.Label(self.window,textvariable=self.status,wraplength=1080).pack(fill='x',padx=12)
        split=ttk.Panedwindow(self.window,orient='horizontal');split.pack(fill='both',expand=True,padx=12,pady=8)
        left=ttk.Frame(split,width=330);left.pack_propagate(False);split.add(left,weight=1)
        self.text=tk.Text(left,wrap='word',font=ui.BODY_FONT,width=32)
        scrollbar=ttk.Scrollbar(left,command=self.text.yview);scrollbar.pack(side='right',fill='y')
        self.text.configure(yscrollcommand=scrollbar.set);self.text.pack(fill='both',expand=True)
        self.chart=ttk.Frame(split,width=700);self.chart.pack_propagate(False);split.add(self.chart,weight=3)
        self.export_button=ttk.Button(self.window,text='导出曲线与对照报告',command=self.export,state='disabled');self.export_button.pack(anchor='e',padx=12,pady=12)
        self.window.protocol('WM_DELETE_WINDOW',self.close)
    def run(self):
        if self.future is not None:return
        try:
            project=self.app.get_project();self.cancel.clear()
            if self.mode=='wind':
                from .wind_scan import scan_wind
                values={key:int(v.get()) if key=='workers' else float(v.get()) for key,v in self.settings.items()}
                self.future=self.executor.submit(scan_wind,project,**values,cancel=self.cancel)
            else:
                from .ork_compare import compare_project
                self.future=self.executor.submit(compare_project,project,self.cancel)
        except (ValueError,ProjectError) as error:messagebox.showerror('请检查参数',str(error),parent=self.window);return
        self.run_button.state(['disabled']);self.export_button.state(['disabled']);self.status.set('正在计算…')
        self.poll_job=self.window.after(80,self.poll)
    def poll(self):
        self.poll_job=None
        if self.closed:return
        if not self.future.done():self.poll_job=self.window.after(80,self.poll);return
        try:
            result=self.future.result();self.result=result
            self.text.delete('1.0','end')
            if self.mode=='wind':
                maximum=result['recommended_max_wind_m_s'];label='无可用建议值' if maximum is None else f'{maximum:.3f} m/s'
                self.status.set('建议风速上限 '+label)
                from .wind_scan import scan_lines
                lines=scan_lines(result)
            else:
                self.status.set(f"高度曲线RMSE {result['altitude_rmse_m']:.4g} m")
                from .ork_import import compatibility_text
                def fmt(value):return '未取得' if value is None else f'{value:.5g}'
                lines=[f"{r['label']}\n本程序 {fmt(r['app'])}\nORK {fmt(r['openrocket'])}\n差值 {fmt(r['difference'])}\n相对差值 {fmt(None if r['relative_difference'] is None else r['relative_difference']*100)}%\n" for r in result['metrics']]
                lines.append(compatibility_text(result['compatibility']))
            self.text.insert('1.0','\n'.join(lines))
            from .gui import _plot_widgets
            Toolbar,Canvas=_plot_widgets()
            for child in self.chart.winfo_children():child.destroy()
            self.canvas=Canvas(result,'wind_scan' if self.mode=='wind' else 'ork_compare',self.chart,self.app.render_executor)
            toolbar=Toolbar(self.canvas,self.chart,pack_toolbar=False);toolbar.pack(side='bottom',fill='x')
            self.canvas.get_tk_widget().pack(fill='both',expand=True)
            self.export_button.state(['!disabled'])
        except Exception as error:
            self.status.set('计算未完成');messagebox.showerror('计算失败',str(error),parent=self.window)
        self.future=None;self.run_button.state(['!disabled'])
    def export(self):
        folder=filedialog.askdirectory(parent=self.window,title='选择报告目录')
        if not folder or self.result is None:return
        from datetime import datetime
        target=Path(folder)/(( '风速扫描_' if self.mode=='wind' else 'ORK对照_')+datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
        from .wind_scan import export_scan
        from .ork_compare import export_comparison
        writer=export_scan if self.mode=='wind' else export_comparison
        self.export_future=self.app.render_executor.submit(writer,self.result,target)
        self.run_button.state(['disabled']);self.export_button.state(['disabled']);self.status.set('正在导出报告…')
        self.export_job=self.window.after(80,self.poll_export)
    def poll_export(self):
        self.export_job=None
        if self.closed:return
        if not self.export_future.done():self.export_job=self.window.after(80,self.poll_export);return
        try:self.status.set('报告已导出 '+str(self.export_future.result()))
        except Exception as error:messagebox.showerror('导出失败',str(error),parent=self.window)
        self.export_future=None;self.run_button.state(['!disabled']);self.export_button.state(['!disabled'])
    def close(self):
        if self.closed:return
        self.closed=True;self.cancel.set()
        if self.poll_job is not None:self.window.after_cancel(self.poll_job)
        if self.export_job is not None:self.window.after_cancel(self.export_job)
        self.window.destroy();self.executor.shutdown(wait=False,cancel_futures=True)


def open_ork(app):
    from .ork_import import import_ork, compatibility_text, read_document
    from .motor import read_eng
    if app.busy or not app._confirm_discard():return
    filename=filedialog.askopenfilename(parent=app.root,title='导入OpenRocket项目',filetypes=[('OpenRocket','*.ork'),('XML','*.xml')])
    if not filename:return
    try:
        root,_=read_document(filename);simulations=root.findall('simulations/simulation');index=0
        if len(simulations)>1:
            choice=simpledialog.askinteger('选择仿真配置','\n'.join(f"{i+1}. {s.findtext('name','未命名')}" for i,s in enumerate(simulations)),parent=app.root,minvalue=1,maxvalue=len(simulations))
            if choice is None:return
            index=choice-1
        from .ork_import import motor_search_paths
        directories=motor_search_paths(filename)
        imported=import_ork(filename,motor_directories=directories,simulation_index=index)
        if imported['motor_request']:
            request=imported['motor_request']
            engine=filedialog.askopenfilename(parent=app.root,title='选择 '+request['designation']+' 的ENG推力文件',filetypes=[('RASP发动机','*.eng')])
            if not engine:
                messagebox.showinfo('导入兼容性报告',compatibility_text(imported['report']),parent=app.root);return
            motors=read_eng(engine);selected=0
            if len(motors)>1:
                selected=simpledialog.askinteger('选择发动机','\n'.join(f'{i+1}. {m["name"]}' for i,m in enumerate(motors)),parent=app.root,minvalue=1,maxvalue=len(motors))
                if selected is None:return
                selected-=1
            imported=import_ork(filename,motor_record=motors[selected],simulation_index=index)
        messagebox.showinfo('导入兼容性报告',compatibility_text(imported['report']),parent=app.root)
        if imported['project'] is not None:
            app.filepath=None;app.load_into_form(imported['project']);app.dirty=True;app._update_title();app.show_page('概览')
            app.status.set('已导入ORK项目，可运行仿真或使用“一键对照”')
    except (OSError,ValueError,ProjectError) as error:messagebox.showerror('ORK导入失败',str(error),parent=app.root)
