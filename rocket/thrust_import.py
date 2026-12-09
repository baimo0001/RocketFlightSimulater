"""HX711 CSV import; preserve raw data and make preprocessing explicit."""
import math
from .measurements import inspect_csv
from .project import ProjectError


def read_hx711_curve(path,segment=None,force_column='force_N',zero_force_n=0.,threshold_n=.1,
                      start_time_s=None,end_time_s=None):
    data=inspect_csv(path)
    if 'elapsed_ms' not in data['columns'] or force_column not in data['columns']:
        raise ProjectError('采集卡记录需要 elapsed_ms 和所选推力列')
    if force_column not in ('force_N','kalman_force_N'):
        raise ProjectError('请选择牛顿推力列，不能把原始计数当作牛顿')
    segments=list(dict.fromkeys(row.get('segment','0') for row in data['rows']))
    if segment is None:
        if len(segments)!=1:
            raise ProjectError('多个采集段不能合并，请选择采集段：'+', '.join(segments))
        segment=segments[0]
    segment=str(segment)
    if segment not in segments:
        raise ProjectError('所选采集段不存在')
    for value in (zero_force_n,threshold_n):
        if not isinstance(value,(float,int)) or isinstance(value,bool) or not math.isfinite(value):
            raise ProjectError('去皮和阈值须为有限数值')
    if threshold_n < 0:
        raise ProjectError('推力识别阈值不能为负')
    raw=[]
    for row in data['rows']:
        if row.get('segment','0')!=segment:
            continue
        try:
            time=float(row['elapsed_ms'])*.001;force=float(row[force_column])
        except (TypeError,ValueError) as exc:
            raise ProjectError('所选推力列缺少牛顿读数，请先完成采集卡标定') from exc
        if not math.isfinite(time) or not math.isfinite(force) or time < 0:
            raise ProjectError('推力记录含非法时间或非有限数值')
        if raw and time <= raw[-1][0]:
            raise ProjectError('采集时间重复或倒退，请选择单个连续采集段')
        raw.append([time,force])
    if len(raw)<3:
        raise ProjectError('所选采集段至少需要3个点')
    corrected=[max(0.,force-zero_force_n) for _,force in raw]
    if start_time_s is None and end_time_s is None:
        active=[i for i,value in enumerate(corrected) if value>threshold_n]
        if not active:
            raise ProjectError('未找到正向推力，请核对力方向、去皮和识别阈值')
        first,last=max(0,active[0]-1),min(len(raw)-1,active[-1]+1)
    else:
        start=raw[0][0] if start_time_s is None else float(start_time_s)
        end=raw[-1][0] if end_time_s is None else float(end_time_s)
        if not math.isfinite(start) or not math.isfinite(end) or start >= end:
            raise ProjectError('推力区间需要有限、递增的起止时间')
        indices=[i for i,(time,_) in enumerate(raw) if start<=time<=end]
        if len(indices)<3:
            raise ProjectError('所选时间区间数据不足')
        first,last=indices[0],indices[-1]
    if corrected[first]>threshold_n or corrected[last]>threshold_n:
        raise ProjectError('区间首尾仍有明显推力，请扩大区间保留点火前与燃尽后数据')
    origin=raw[first][0]
    curve=[[time-origin,corrected[i]] for i,(time,_) in enumerate(raw) if first<=i<=last]
    curve[0][1]=curve[-1][1]=0.
    if not any(row[1]>0 for row in curve):
        raise ProjectError('处理后推力均为零')
    metadata={key:data[key] for key in ('source_name','source_sha256','encoding')}
    metadata.update(segment=segment,force_column=force_column,zero_force_n=zero_force_n,threshold_n=threshold_n,
                    start_time_s=raw[first][0],end_time_s=raw[last][0],raw_samples=raw,
                    processing='毫秒转秒并平移起点；减指定去皮值；负值归零；阈值以下首尾设零，不缩放推力')
    return {'curve':curve,'measurement':metadata}


def choose_hx711_import(parent,path,data):
    import tkinter as tk
    from tkinter import ttk,simpledialog,messagebox
    from . import ui_style as ui
    force_labels={'force_N':'实测推力（未滤波）','kalman_force_N':'卡尔曼滤波推力'}
    class ImportDialog(simpledialog.Dialog):
        def body(self,master):
            self.configure(background=ui.PANEL);master.configure(background=ui.PANEL)
            self.values={}
            segments=list(dict.fromkeys(row.get('segment','0') for row in data['rows']))
            settings=[('segment','采集段',segments[0] if len(segments)==1 else '请选择',segments),
                ('force_column','推力数据',force_labels['force_N'],[force_labels[c] for c in force_labels if c in data['columns']]),
                ('zero_force_n','去皮推力 / N','0',None),('threshold_n','区间识别阈值 / N','0.1',None),
                ('start_time_s','起始时间 / s（空=自动）','',None),('end_time_s','结束时间 / s（空=自动）','',None)]
            for row,(key,label,value,choices) in enumerate(settings):
                ttk.Label(master,text=label).grid(row=row,column=0,sticky='w',padx=5,pady=5)
                variable=tk.StringVar(value=value);self.values[key]=variable
                widget=ttk.Combobox(master,textvariable=variable,values=choices,state='readonly') if choices else ttk.Entry(master,textvariable=variable)
                widget.grid(row=row,column=1,sticky='ew',padx=5,pady=5)
            ttk.Label(master,text='会减去指定去皮值、负值归零，并将区间首尾的小噪声设零。原始记录与处理设置保存在项目中。',wraplength=450).grid(row=6,column=0,columnspan=2,pady=10)
        def buttonbox(self):
            box=ttk.Frame(self,padding=(12,4,12,12))
            ttk.Button(box,text='取消',command=self.cancel).pack(side='right',padx=(8,0))
            ttk.Button(box,text='确认导入',command=self.ok,style='Primary.TButton').pack(side='right')
            box.pack(fill='x')
            self.bind('<Return>',self.ok);self.bind('<Escape>',self.cancel)
        def validate(self):
            try:
                values={k:v.get() for k,v in self.values.items()}
                args={k:float(values[k]) if values[k].strip() else None for k in ('zero_force_n','threshold_n','start_time_s','end_time_s')}
                force=next((key for key,label in force_labels.items() if label==values['force_column']),values['force_column'])
                self.checked=read_hx711_curve(path,segment=values['segment'],force_column=force,**args)
                return True
            except Exception as exc:
                messagebox.showerror('推力记录未导入',str(exc),parent=self);return False
        def apply(self):
            self.result=self.checked
    return ImportDialog(parent,title='导入 HX711 实测推力').result
