"""Plots only use archived samples and the completed comparisons. No integrator calls."""
import json,gzip,math,csv
from pathlib import Path
import numpy as np
from matplotlib import pyplot as plt
from matplotlib import font_manager
from tools.rail_nose_events import env,read,csvfile,require,sha

navy='#124c78'; amber='#b64a20'; teal='#137768'; gray='#526371'
font=next((p for p in [Path('/System/Library/Fonts/STHeiti Light.ttc'),Path('/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc')] if p.exists()),None)
if font:
    font_manager.fontManager.addfont(str(font))
    plt.rcParams.update({'font.family':font_manager.FontProperties(fname=str(font)).get_name()})
plt.rcParams.update({'font.size':11,'axes.spines.right':False,'axes.spines.top':False,'axes.unicode_minus':False,
                     'text.color':'#182c3b','axes.labelcolor':'#182c3b','axes.edgecolor':'#9ba8b1',
                     'xtick.color':gray,'ytick.color':gray,'xtick.labelsize':10,'ytick.labelsize':10})

def format_axes(ax):
    ax.set_axisbelow(True)
    ax.grid(axis='y',color='#dfebef',linewidth=.75)
    ax.tick_params(length=2.8)
    ax.set_facecolor('white')

def torque(out):
    src=env('DROOT')/'同状态系数对照'/'逐时刻系数.csv.gz'
    with gzip.open(src,'rt',encoding='utf-8-sig') as f:
        rd=csv.reader(f)
        header=next(rd)
        keys=np.array([r[0] for r in rd])
    cols=['pitch_rate_rad_s','q_pa','diameter_m','or_damp','app_damp_aero','app_damp_total','app_damp_jet','tau_s']
    raw=np.loadtxt(src,delimiter=',',skiprows=1,usecols=[header.index(c) for c in cols])
    rate,q,d,ref,aero,tot,jet,t=raw.T
    require(len(keys)==150313 and len(set(keys))==200 and np.all(t<=1.5000001)
            and np.max(abs(tot-aero-jet))<1e-10,'archived rates')
    require(max(abs(rate))<2,'bin range')
    k=-1000.*q*math.pi*d**3/4.
    traces=dict(ref=ref*k,linear_aero=aero*k,jet=jet*k,linear_total=tot*k)
    gap=abs(traces['ref']-traces['linear_aero'])
    conf=np.array([s.split('_')[1] for s in keys])
    csvrows=[]
    for mode in ('magnitude','signed'):
        for j in range(0 if mode=='magnitude' else -20,20):
            x=abs(rate) if mode=='magnitude' else rate
            m=(x>=j/10)&(x<(j+1)/10)
            if not m.any():continue
            z=gap[m]
            factors=len(set(conf[m]))
            row=dict(mode=mode,lo=j/10,hi=(j+1)/10,n=int(m.sum()),cases=len(set(keys[m])),configs=factors,
                     rate_median=np.median(x[m]),delta_abs_median_mNm=np.median(z),
                     delta_abs_p95_mNm=np.percentile(z,95),delta_abs_max_mNm=max(z),
                     rate_at_max=rate[m][np.argmax(z)],id_at_max=keys[m][np.argmax(z)])
            for label,y in traces.items():
                v=abs(y[m]) if mode=='magnitude' else y[m]
                for quantile in (25,50,75):row[label+'_p%d_mNm'%quantile]=np.percentile(v,quantile)
            csvrows.append(row)
    csvfile(out/'力矩角速度分箱.csv',csvrows)
    with gzip.open(out/'阻尼力矩逐点.csv.gz','wt',encoding='utf-8-sig',newline='',compresslevel=2) as stream:
        wr=csv.writer(stream,lineterminator='\n')
        wr.writerow(['id','tau_s','pitch_rate_rad_s','q_pa','diameter_m']+[s+'_mNm' for s in traces]+['abs_aero_delta_mNm'])
        for key,vals in zip(keys,zip(t,rate,q,d,*traces.values(),gap)):
            wr.writerow([key]+[format(x,'.12g') for x in vals])
    (out/'阻尼来源.json').write_text(json.dumps(dict(source=src.name,sha256=sha(src),n=len(keys),cases=len(set(keys)),
                                      tmax=max(t),max_gap=max(gap),peak_rate=rate[np.argmax(gap)]),indent=2))
    fig,axs=plt.subplots(1,2,figsize=(9.55,3.25),gridspec_kw={'width_ratios':[1.23,1]})
    left,right=axs
    for ax in axs:format_axes(ax)
    s=[r for r in csvrows if r['mode']=='signed']
    left.axhline(0,c='#b4c4cd',lw=.8)
    left.axvline(0,c='#b4c4cd',lw=.8)
    for col,name,color,mk in [('linear_aero','软件线性气动阻尼',navy,'o'),('ref','OpenRocket 阻尼',amber,'s')]:
        left.plot([r['rate_median'] for r in s],[r[col+'_p50_mNm'] for r in s],marker=mk,ms=3.2,
                  lw=1.8,color=color,label=name)
    left.set(xlabel='有符号俯仰角速度（rad/s）',xlim=(-2,2),ylim=(-130,130),xticks=[-2,-1,0,1,2])
    left.set_title('阻尼力矩中位数（mN·m）',loc='left',fontsize=12,pad=9)
    left.legend(loc='lower left',frameon=False,fontsize=9.8)
    b=[r for r in csvrows if r['mode']=='magnitude']
    print('max bin',max(b,key=lambda r:r['delta_abs_median_mNm']))
    x=np.arange(.05,2,.1)
    y=np.array([r['delta_abs_median_mNm'] for r in b])
    right.bar(x,y,width=.082,color=[teal if i==np.argmax(y) else '#87b6ca' for i in range(len(b))])
    right.set(xlabel='俯仰角速度绝对值（rad/s）',xlim=(0,2),ylim=(0,23),xticks=[0,.5,1.,1.5,2.])
    right.set_title('逐点力矩差绝对值的中位数（mN·m）',loc='left',fontsize=12,pad=9)
    right.text(x[y.argmax()],y.max()+.55,format(y.max(),'.2f'),ha='center',color=teal,fontsize=11)
    fig.subplots_adjust(left=.062,right=.983,bottom=.205,top=.853,wspace=.21)
    fig.savefig(out/'阻尼力矩与角速度.png',dpi=230);plt.close(fig)

def scatter(out):
    rows=read(out/'开关N前后200组.csv')
    fig,axes=plt.subplots(1,2,figsize=(9.55,3.22),gridspec_kw={'width_ratios':[1.05,1]})
    for i,ax in enumerate(axes):
        format_axes(ax)
        ax.axhline(0,color=gray,lw=.7)
        ax.axhline(1,color='#907a64',ls='--',lw=.9)
        if not i:ax.axhline(-1,color='#907a64',ls='--',lw=.9)
        for name,kind,c,mark in [('原达标',0,navy,'o'),('原未达标',1,amber,'o'),('翻滚',2,teal,'^')]:
            members=[r for r in rows if (2 if int(r['tumble']) else int(r['fail']))==kind]
            y=['land_cum_pp','new_land_cum_pp'][i]
            ax.scatter([float(r['alpha_exit_deg']) for r in members],[float(r[y]) for r in members],
                       c=c,s=15 if kind!=2 else 32,marker=mark,linewidth=.28,edgecolor='white',alpha=.85,label=name)
        ax.set(xlabel='离轨攻角代理值（度）',xlim=(0,60),xticks=np.arange(0,61,10))
        ax.set_title(['三项开启（1110）','增加鼻锥项（1111，纵轴放大）'][i],loc='left',fontsize=12,pad=7)
    axes[0].set(ylim=(-7.25,1.35),yticks=[-7,-5,-3,-1,0,1],ylabel='顺风偏差（%）')
    axes[1].set(ylim=(-.045,1.066),yticks=[0,.2,.4,.6,.8,1.])
    axes[0].legend(loc='lower left',frameon=False,fontsize=10,handlelength=1)
    fig.subplots_adjust(left=.078,right=.982,bottom=.205,top=.87,wspace=.16)
    fig.savefig(out/'顺风偏差前后.png',dpi=230);plt.close(fig)

if __name__=='__main__':
    out=env('NOUT')
    torque(out);scatter(out)

