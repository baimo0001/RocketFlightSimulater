"""Compare the cached runs and phase-limited diagnostics. No threshold tuning."""
import argparse
import csv
import json
from pathlib import Path
import shutil
import numpy as np
from scipy.stats import spearmanr

from tools.rail_analysis import read, main_rows
from tools.rail_comparison import read_trace,ref_events
from tools.rail_descent_log import selected
from tools.rail_metrics import holdout
from tools.rail_phases import downwind, EVENTS, INTERVALS, states
from tools.rail_study import stage_of, STUDY
from tools.rules_dataset import write_json


def sheet(out,name,columns,rows):
    with (out/(name+'.csv')).open('w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.writer(stream)
        writer.writerow(columns)
        for row in rows:
            if len(row)!=len(columns): raise ValueError((name,len(row),len(columns)))
            writer.writerow(row)


def summarize(folder,out):
    cache=folder/'crossflow-phases'
    root=out/'validation'
    grid={r['id']:r for r in main_rows() if r['wind_m_s']}
    entries=sorted(grid)
    original={r['id']:r for r in read('cross') if r['wind_m_s']}
    variants={k:{r['id']:r for r in read(k,root)} for k in ('predeploy','powered','preburnout')}
    if len(entries)!=200 or any(set(r)!=set(entries) for r in variants.values()):
        raise ValueError('Unexpected input set')
    phases={(r['id'],r['solver']):r for r in read('phases')}
    from tools.rail_study import cases
    archived={e['id']:folder/stage_of(e)/e['id'] for e in cases('grid')}
    scale=np.array([100/grid[key]['reference_radius_m'] for key in entries])
    rail=np.array([grid[key]['rail_m'] for key in entries])
    wind=np.array([grid[key]['wind_m_s'] for key in entries])
    angle=np.array([grid[key]['proxy_deg'] for key in entries])
    low=angle<12
    a=np.array([grid[key]['along_pct'] for key in entries])
    c=np.array([original[key]['along_pct'] for key in entries])
    pre,power,burn=[np.array([bucket[key]['rerun_pct'] for key in entries]) for bucket in variants.values()]
    if not np.array_equal(c,pre) or not np.array_equal(power,burn):
        raise ValueError('Stage equivalence failed. Inspect case rows.')
    detail=[]
    parts={'基线':[], '原横流':[], '开伞前横流':[], '仅动力段':[], '仅燃尽前':[]}
    for i,key in enumerate(entries):
        r=grid[key]
        ref_path=archived[key]
        ref=states(ref_path,'or')
        direction=downwind(r['from_deg'])
        ref_position=ref['pos'][-5:,:2]@direction
        for name,code in [('基线','app'),('原横流','cross')]:
            record=phases[key,code]
            parts[name].append([record[k+'_m'] for k in INTERVALS]+[record['total_m'],record['wind_duration_m'],record['relative_motion_m']])
        p=variants['predeploy'][key]
        for name,variant in [('开伞前横流','predeploy'),('仅动力段','powered'),('仅燃尽前','preburnout')]:
            directory=cache/variant/key
            state=np.load(directory/'states.npy')
            ev=json.loads((directory/'events.json').read_text())
            if variant=='predeploy':
                equal=np.array_equal(state,np.load(ref_path/'cross.npy'))
                equal &= ev==json.loads((ref_path/'cross-events.json').read_text())
                if not equal or p['trajectory_delta_m'] or p['apogee_delta_m'] or p['unequal_post_chute_rhs']:
                    raise ValueError(('Deployment check',key))
            t=np.array([ev[k] for k in EVENTS])
            idx=abs(state[:,0,None]-t).argmin(0)
            if max(abs(state[idx,0]-t))>1.e-8:raise ValueError(key)
            diff=state[idx,1:3]@direction-ref_position
            delta=np.diff(diff)
            duration=wind[i]*((t[-1]-t[-2])-(ref['time'][-1]-ref['time'][-2]))
            if abs(diff[-1]-variants[variant][key]['rerun_along_m'])>1.e-5:raise ValueError(key)
            parts[name].append([*delta,diff[-1],duration,delta[-1]-duration])
        detail.append([key,r['configuration'],rail[i],wind[i],angle[i],a[i],c[i],pre[i],power[i],burn[i],
                       c[i]-a[i],power[i]-c[i],p['trajectory_delta_m'],p['apogee_delta_m'],int(equal),
                       int(p['after_chute_rhs']),int(p['unequal_post_chute_rhs']),p['app_sha256'],p['reference_sha256']])
    sheet(out,'横流分段_200组对照',['工况','构型','导轨_m','风速_m_s','离轨攻角_deg','基线_pct','原横流_pct',
          '只到开伞前_pct','仅动力段_pct','仅燃尽前_pct','原横流减基线_百分点','仅动力段减原横流_百分点',
          '开伞前版与原横流的二维差_m','最高点差_m','事件和存档状态完全相同','开伞后导数核对次数','导数不一致次数',
          '软件输入_SHA256','参考输入_SHA256'],detail)
    parts={k:np.array(v) for k,v in parts.items()}
    for k,v in parts.items():
        if np.max(abs(v[:,:4].sum(1)-v[:,4]))>1.e-5:
            raise ValueError(('Phase sum not closed',k))
    groups={'全网格':wind>0,'攻角小于12度':low,**{f'{l:g} m':rail==l for l in sorted(set(rail))},
            '0.4 m / 8 m/s':(rail==.4)&(wind==8),'6 m / 6 m/s':(rail==6)&(wind==6)}
    summary=[]
    phase=[]
    by_case=[]
    for name,mask in groups.items():
        for model,y in zip(parts,(a,c,pre,power,burn)):
            m=abs(y[mask])
            regression=m-abs(a[mask])
            summary.append([name,model,len(m),np.median(y[mask]),min(y[mask]),max(y[mask]),
                            m.mean(),np.median(m),np.percentile(m,90),np.percentile(m,95),max(m),
                            sum(m>5),sum(m>10),sum(regression<0),sum(regression< -1),sum(regression>1),max(regression)])
            values=parts[model][mask]
            phase.append([name,model,len(m),*values.mean(0),*(values*scale[mask,None]).mean(0)])
            if name in ('0.4 m / 8 m/s','6 m / 6 m/s'):
                for i in np.flatnonzero(mask):
                    by_case.append([entries[i],model,rail[i],wind[i],angle[i],*parts[model][i],y[i]])
    sheet(out,'采用判据_分层复核',['分组','模型','组数','有符号中位_pct','有符号最小_pct','有符号最大_pct',
          '绝对偏差均值_pct','绝对偏差中位_pct','绝对P90_pct','绝对P95_pct','绝对最大_pct','大于5%','大于10%',
          '较基线改善','改善大于1个百分点','较基线变差大于1个百分点','最大退化_百分点'],summary)
    fields=['离轨至燃尽','燃尽至最高点','最高点至开伞','伞降','合计','伞降中风速乘时长差','伞降中相对运动差']
    sheet(out,'A4_阶段均值',['分组','模型','样本数']+[s+suffix for suffix in ('_m','_pct') for s in fields],phase)
    sheet(out,'A4_两格逐次',['工况','模型','导轨_m','风速_m_s','离轨攻角_deg']+[s+'_m' for s in fields]+['顺风差_pct'],by_case)
    auc=holdout(root)
    write_json(root/'check.json',dict(auc=auc,low_n=int(low.sum()),
             post_chute_evaluations=int(sum(r['after_chute_rhs'] for r in variants['predeploy'].values())),
             post_chute_unequal=int(sum(r['unequal_post_chute_rhs'] for r in variants['predeploy'].values())),
             low_increment_median_pp=np.median(c[low]-a[low]),
             low_increment_angle_rho=float(spearmanr(angle[low],c[low]-a[low]).statistic),
             low_original_angle_rho=float(spearmanr(angle[low],c[low]).statistic)))
    for item in phase:
        if item[0] in ('攻角小于12度','6 m / 6 m/s','0.4 m / 8 m/s') and item[1] in ('原横流','基线','仅动力段'):
            print(item[:2],np.round(item[3:10],3),np.round(item[10:],3))
    relaxation(cache,out)


def relaxation(cache,out):
    diagnostic=cache/'or'
    shutil.copyfile(diagnostic/'diagnostic_manifest.csv',out/'validation/diagnostic_manifest.csv')
    log,indices=[],[]
    for e in selected():
        path=diagnostic/e['id']
        ev=ref_events(path)
        p=e['project']
        speed=p['wind']['speed_m_s']
        axis=downwind(p['wind']['direction_deg'])
        deploy=read_trace(path,'deployment-states.csv')[0]
        table=read_trace(path,'states.csv')
        rows=table[table[:,0]>=deploy[0]-1.e-9]
        if abs(rows[0,0]-deploy[0])>1.e-8 or abs(rows[-1,0]-ev['GROUND_HIT'])>1.e-7:
            raise ValueError(e['id'])
        t=rows[:,0]-deploy[0]
        v=rows[:,4:6]@axis
        relative=v-speed
        for dt,x,z in zip(t,rows,v):
            log.append([e['id'],int('TUMBLE' in ev),dt,z,z-speed,x[4],x[5],x[6],x[3]])
        reached=np.flatnonzero(abs(relative)<=.1*abs(relative[0]))
        indices.append([e['id'],p['launch']['rail_length_m'],speed,int('TUMBLE' in ev),
                        relative[0],*[np.interp(x,t,relative) for x in (.5,1.,2.,3.,5.)],
                        relative[-1],t[reached[0]] if len(reached) else None])
    sheet(out,'OR_开伞后速度原始日志',['工况','先前翻滚','开伞后时间_s','顺风地速_m_s','顺风相对空气速度_m_s',
          '东向速度_m_s','北向速度_m_s','垂直速度_m_s','高度_m'],log)
    sheet(out,'OR_水平松弛',['工况','导轨_m','风速_m_s','先前翻滚','初始顺风相对速度_m_s','0.5秒','1秒','2秒','3秒','5秒',
          '落地','首次降到初始绝对值10%以内的记录_s'],indices)
    for speed in (6,8):
        print('abs slip',speed,np.median(abs(np.array([r[4:] for r in indices if r[2]==speed])),axis=0))


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    for k in ('folder','out'):parser.add_argument('--'+k,type=Path,required=True)
    summarize(**vars(parser.parse_args()))
