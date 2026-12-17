"""Small UTF-8 tables for the two sequential decision points."""
import csv
import json
from tools.rail_analysis import read, STUDY, main_rows


def interim(out,root=STUDY):
    out.mkdir(exist_ok=True,parents=True)
    summary=json.loads((root/'A0-A3.json').read_text())
    a=summary['A3']
    def stat(step,indicator,key):
        return summary[step][indicator][key]['value']
    def save(name,rows):
        with (out/(name+'.csv')).open('w',encoding='utf-8-sig',newline='') as f:
            csv.writer(f).writerows(rows)
    result=[['检查','样本数','指标','结果','单位','判据或解释']]
    for engine,label in [('app','本软件'),('ref','OpenRocket')]:
        for key,unit,limit in [('repeat_m','m','≤1'),('repeat_height_pct','%','≤0.1')]:
            result.append(['A0',10,label+('落点最大复现差' if key=='repeat_m' else '最高点最大复现差'),
                           summary['A0'][engine+'_'+key]['value'],unit,limit])
    for k,label,unit,lim in [('height_bias_pct','最高点最大相对差','%','≤1'),('vector_error_m','二维落点最大差','m','≤2')]:
        result.append(['A1',50,label,summary['A1'][k]['value'],unit,lim])
    for group,n in [('corners',4),('grid',250)]:
        for k,label in [('exit_dt_pct','离轨时刻'),('exit_dv_pct','离轨地速')]:
            result.append(['A2',n,label+'最大相对差',stat('A2',group,k),'%','≤3'])
    result.extend([['A3',200,'有风样本 Spearman ρ',a['rho'],'','描述性统计'],
                   ['A3',200,'随机截距幂函数指数',a['power'],'','按构型整组重抽 3000 次'],
                   ['A3',200,'指数区间下限',a['ci95'][0],'','双侧 95%'],
                   ['A3',200,'指数区间上限',a['ci95'][1],'','双侧 95%'],
                   ['A3',40,'固定风速时单调的构型与风速组合',a['rail_monotone'],'组','最大反向变化 %.4f 个百分点'%a['max_reverse_pp']],
                   ['A3',50,'固定导轨时单调的构型与导轨组合',a['wind_monotone'],'组','只含非零风速']])
    save('A1-A3_汇总',result)
    fields=('rail_m','wind_m_s','n','app_speed_m_s','proxy_deg','along_error_m','along_pct','vector_error_m',
            'height_bias_pct','max_abs_dt_pct','max_abs_dv_pct','excess')
    labels=['导轨_m','平均风速_m_s','构型数','离轨地速中位数_m_s','离轨攻角中位数_deg','顺风差中位数_m',
            '顺风差占参考距离中位数_pct_零风不计','二维位置差中位数_m','最高点有符号偏差中位数_pct',
            '离轨时间最大相对差_pct','离轨地速最大相对差_pct','落点超差数']
    save('A1-A3_25格',[labels]+[[r[k] for k in fields] for r in read('cells',root)])
    detail=main_rows(root)
    save('A1-A3_250组明细',[list(detail[0])]+[list(r.values()) for r in detail])


def phase_table(out, root=STUDY):
    from tools.rail_phases import PILOTS, PAIRS
    data={(r['id'],r['solver']):r for r in read('phases',root)}
    fields=['first_tilt_s','first_axis_s','burnout_app_v','burnout_ref_v','burnout_dv','boost_m','coast_m',
            'delay_m','recovery_m','total_m','wind_duration_m','relative_motion_m','along_pct','closed_m']
    headers=['工况','本软件模型','导轨_m','平均风速_m_s','倾角差首次大于1度_s_空白表示3秒内未过线',
             '轴向夹角首次大于1度_s','燃尽软件顺风速度_m_s','燃尽参考顺风速度_m_s','燃尽顺风速度差_m_s',
             '离轨至燃尽_m','燃尽至最高点_m','最高点至开伞_m','伞降_m','总顺风差_m',
             '伞降中的风速乘时长差_m','伞降中的相对空气运动差_m','总顺风差占参考距离_pct','分段闭合差_m']
    with (out/'A4_顺风位移分解.csv').open('w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.writer(stream)
        writer.writerow(headers)
        for model in ('app','cross'):
            for key in PILOTS+PAIRS:
                r=data[key,model]
                writer.writerow([key,'基线' if model=='app' else '横流',r['rail_m'],r['wind_m_s']]+[r[k] for k in fields])



def windy(out,folder,root=STUDY):
    import math
    import numpy as np
    from tools.rail_comparison import read_trace, STATE, ref_events
    from tools.rail_study import cases,stage_of
    refs={e['id']:folder/stage_of(e)/e['id'] for e in cases('grid')}
    cf={r['id']:r for r in read('cross',root)}
    rows=[]
    for r in main_rows(root):
        if r['wind_m_s']==0: continue
        key = r['id']
        path = refs[key]
        ref = read_trace(path,'rail.csv')
        b = ref[np.argmin(abs(ref[:,0]-r['ref_exit_s']))]
        app = np.load(path/'app.npy')
        a = app[np.argmin(abs(app[:,0]-r['app_exit_s']))]
        assert abs(a[0]-r['app_exit_s'])<1.e-8 and abs(b[0]-r['ref_exit_s'])<1.e-8
        qref=.5*b[3]/(287.053*b[10])*(b[2]*b[11])**2
        cross=cf[key]
        rows.append([key,r['source'],r['configuration'],r['rail_m'],r['wind_m_s'],r['from_deg'],
                     r['app_exit_s'],r['ref_exit_s'],r['app_speed_m_s'],r['ref_speed_m_s'],
                     r['proxy_deg'],r['ref_proxy_deg'],r['exit_alpha_deg'],math.degrees(b[1]),
                     a[STATE.index('dynamic_pressure_pa')],qref,
                     r['ref_down_m']+r['along_error_m'],r['ref_down_m'],r['reference_radius_m'],
                     r['along_error_m'],abs(r['along_error_m']),r['along_pct'],abs(r['along_pct']),
                     r['bias_pct'],r['cross_error_m'],r['vector_error_m'],int(r['landing_10']),
                     r['height_bias_pct'],cross['along_error_m'],cross['along_pct'],abs(cross['along_pct']),
                     abs(cross['along_pct'])-abs(r['along_pct']),cross['height_bias_pct'],int('TUMBLE' in ref_events(path))])
    header=['工况ID','来源工况','构型','导轨_m','风速_m_s','风来向_deg','软件离轨_s','OR离轨_s',
            '软件离轨地速_m_s','OR离轨地速_m_s','软件atan离轨攻角_deg','ORatan离轨攻角_deg',
            '软件实际离轨攻角_deg','OR实际离轨攻角_deg','软件离轨动压_Pa','OR离轨动压_Pa',
            '软件顺风位移_m','OR顺风位移_m','OR二维距离_m','顺风差_软件减OR_m','顺风差绝对值_m',
            '顺风差占OR二维距离_pct','顺风差绝对值占OR二维距离_pct','顺风差占OR顺风位移_pct',
            '侧风差_m','二维位置差_m','二维落点超差_10pct且大于5m','最高点有符号差_pct',
            '横流顺风差_m','横流顺风差占OR二维距离_pct','横流顺风差绝对值占OR二维距离_pct',
            '横流绝对偏差变化_百分点','横流最高点有符号差_pct','OR开伞前翻滚事件_1为有']
    assert len(rows)==len({r[0] for r in rows})==200
    assert all(len(r)==len(header) and np.isfinite(r[3:]).all() for r in rows)
    with (out/'有风主网格_200组.csv').open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.writer(f)
        writer.writerow(header)
        writer.writerows(rows)



def worst_replay(out,root=STUDY):
    phases=sorted((r for r in read('phases',root) if r['id'].endswith('_04_8') and r['solver']=='app'),
                  key=lambda x:x['id'])
    results={(r['id'],r['variant']):r for r in read('replay',root) if r['t_s']==2.}
    canopy={r['id']:r for r in read('descent',root)}
    assert len(phases)==10
    with (out/'A4_最差格子10构型回放.csv').open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.writer(f)
        writer.writerow(['工况','倾角差首次超过1度_s','燃尽顺风速度差_m_s','离轨至燃尽_m','燃尽至最高点_m',
                         '最高点至开伞_m','伞降_m','顺风总差_m','开伞时累计差占比_pct','2秒基线差_m',
                         '2秒回放自身姿态_m','2秒只换姿态_m','2秒只换法向力_m','2秒姿态和法向力_m',
                         '2秒姿态法向力和相对空气速度_m','同初态伞降差_m','同初态时长差贡献_m','同初态相对运动差_m'])
        for r in phases:
            key=r['id']
            writer.writerow([key,r['first_tilt_s'],r['burnout_dv'],r['boost_m'],r['coast_m'],r['delay_m'],
                             r['recovery_m'],r['total_m'],100*r['deployment_cum_m']/r['total_m']]+
                            [results[key,k]['along_m'] for k in
                             ('baseline','self','axis','normal','axis_normal','axis_normal_air')]+
                            [canopy[key][k] for k in ('delta_m','wind_duration_m','relative_motion_m')])

