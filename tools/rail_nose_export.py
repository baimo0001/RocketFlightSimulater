"""Compact, Chinese-language case table. Percentages are numbers in percent, not fractions."""
import shutil,math
from tools.rail_nose_events import env,read,csvfile,require,sha

def export():
    out=env('NOUT')
    results=read(out/'开关N前后200组.csv')
    cells={(r['id'],r['mode'][5:]):r for r in read(out/'四因子3200组.csv')}
    replay={r['id']:r for r in read(out/'同开伞状态回放200组.csv')}
    states={r['id']:r for r in read(out/'四开关事件逐组.csv')}
    summary=[]
    for z in results:
        k=z['id']; r=replay[k]; s=states[k]
        old,new=cells[k,'1110'],cells[k,'1111']
        line={'工况':k,'构型':'C'+z['config'],'导轨长度_m':z['rail_m'],'风速_m_s':z['wind_m_s'],
              '离轨攻角代理值_度':z['alpha_exit_deg'],'参考翻滚':'是' if int(z['tumble']) else '否',
              '原双1%达标':'否' if int(z['fail']) else '是','新双1%达标':'否' if int(z['new_fail']) else '是',
              '顺风偏差负转正':'是' if int(z['neg_to_pos']) else '否',
              '二维差增大':'是' if int(z['worse_vector']) else '否',
              '原二维差_%':z['vector_pct'],'新二维差_%':z['new_vector_pct'],
              '二维差增量_百分点':float(z['new_vector_pct'])-float(z['vector_pct']),
              '原最高点差_%':z['height_pct'],'新最高点差_%':z['new_height_pct'],
              '原顺风偏差_%':z['land_cum_pp'],'新顺风偏差_%':z['new_land_cum_pp'],
              '开关N顺风效应_百分点':z['change_pp'],'参考落点距离_m':s['ref_radius_m']}
        for e,label in [('half','离轨后0.5秒'),('burnout','燃尽'),('apogee','最高点'),('deploy','开伞'),('land','落地')]:
            for prefix,txt in [('','原'),('new_','新')]:
                if e!='land':line[label+txt+'顺风速度差_m_s']=z[prefix+e+'_dv_ms']
                line[label+txt+'顺风位置差_m']=z[prefix+e+'_cum_m']
        for title,name in [('开伞时累计差_百分点','before_deploy_pp'),('开伞状态不同贡献_百分点','entry_state_pp'),
                           ('同开伞状态漂移差_百分点','matched_start_pp'),('同开伞状态伞降时间差_s','matched_duration_s'),
                           ('同起点风乘时间差贡献_百分点','matched_duration_pp'),('同起点相对空气运动贡献_百分点','matched_slip_pp')]:
            line[title]=r[name]
        for label,name in [('最高点_m','apogee_m'),('东向落点_m','east_m'),('北向落点_m','north_m')]:
            line['参考'+label]=new['ref_'+name]
            line['原'+label]=old[name]
            line['新'+label]=new[name]
        summary.append(line)
    require(len(summary)==200,'rows')
    f=out/'鼻锥开关前后_200组明细.csv'
    csvfile(f,summary)
    shutil.copyfile(f,env('DROOT')/f.name)
    print('cases',len(summary),'cols',len(summary[0]),sha(f))

if __name__=='__main__':export()

