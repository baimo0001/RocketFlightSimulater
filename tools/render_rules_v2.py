"""Render the acceptance report from recorded results; never update thresholds."""
import argparse
import json
from tools.rules_dataset import DATA, ROOT, write_json, digest
from rocket.launch_rules import METRICS
from tools.rules_case_tables import write_tables


def read(name):return json.loads((DATA/name).read_text())
def percent(value):return '不可估计' if value is None else f'{100*value:.2f}%'
def interval(row,key):
    bounds=row.get(key+'_wilson95')
    return percent(row[key])+(' ['+'，'.join(percent(v) for v in bounds)+']' if bounds else '')


def prospective_plot(report):
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    fig=Figure(figsize=(10,8),layout='constrained');FigureCanvasAgg(fig);axes=fig.subplots(2,2)
    for column,(model,values) in enumerate(report['models'].items()):
        for row,(label,output) in enumerate(values['outputs'].items()):
            ax=axes[row,column];curve=output['score_roc'];points=curve['points']
            if points:ax.plot([p['fpr'] for p in points],[p['tpr'] for p in points],label=f"Frozen scores, AUC={curve['auc']:.3f}")
            metric=output['metrics']['notice']
            if metric['recall'] is not None and metric['false_positive_rate'] is not None:
                ax.scatter(metric['false_positive_rate'],metric['recall'],marker='x',s=80,label='Frozen notice threshold')
            ax.axvline(.1,linestyle=':',color='grey');ax.axhline(.95,linestyle=':',color='grey')
            ax.set(title=model+' / '+label,xlabel='False positive rate',ylabel='Recall',xlim=(-.03,1.03),ylim=(-.03,1.03));ax.legend(fontsize=8)
    fig.savefig(DATA/'roc_prospective.png',dpi=150)


def main():
    rules=read('rules_v2.json');prospective=read('prospective_evaluation.json');training=read('evaluation.json')
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--plot',action='store_true',help='Also regenerate the prospective ROC image')
    if parser.parse_args().plot:prospective_plot(prospective)
    write_tables()
    paired=read('paired.json');adoption=read('adoption.json');finite=read('finite_angle_adoption.json')
    convergence=read('convergence.json');public=read('public_flight_evaluation.json')
    example=read('example_summary.json')
    supplement=read('valetudo/summary.json')
    index={(r['id'],r['model'],r['attitude']):r for r in paired['rows']}
    convergence_metrics={key:max(abs(r[key]-index[(r['id'],r['model'],r['attitude'])][key])/max(abs(r[key]),1.) for r in convergence['rows']) for key in ('apogee_m','distance_m','alpha_over_5_duration_s','lateral_impulse_proxy_pa_s')}
    largest_step=max(r['max_rotation_step_period_fraction'] for r in paired['rows'])
    adoption_pass=all(r['passed'] for r in adoption['crossflow'].values())
    accuracy_pass=all(row['metrics']['notice']['recall'] is not None and row['metrics']['notice']['recall']>=.98 and row['metrics']['notice']['false_positive_rate'] is not None and row['metrics']['notice']['false_positive_rate']<.1 for model in prospective['models'].values() for row in model['outputs'].values())
    gate=dict(rules_sha256=rules['sha256'],prospective_sha256=prospective['sha256'],models={})
    for model,values in prospective['models'].items():
        gate['models'][model]={}
        for label,row in values['outputs'].items():
            precision=row['metrics']['exceeded']['precision']
            gate['models'][model][label]=dict(enabled=bool(rules['models'][model]['outputs'][label]['exclusion_enabled'] and precision is not None and precision>=.9),
                prospective_precision=precision,basis='Both nested LOCO and frozen prospective precision >= 0.90')
    gate['sha256']=digest(gate)
    write_json(ROOT/'rocket/assets/rules_v2_deployment.json',gate)
    write_json(DATA/'acceptance.json',dict(crossflow_adoption_passed=adoption_pass,prospective_warning_targets_passed=accuracy_pass,
        enable_crossflow_by_default=adoption_pass,release_1_7_0=adoption_pass and accuracy_pass,
        convergence_relative_differences=convergence_metrics,max_rotation_step_over_period=largest_step,
        tutorial_valid_fraction=example['valid_fraction'],rules_sha256=rules['sha256']))
    lines=['# 横流与误差预警 v2 验收报告','',
        '**没有发布 1.7.0。** 横流保持默认关闭，版本保持 1.6.0。B 档的误差中位数下降，但单工况退化超过门槛，A 档中位误差没有下降。冻结规则后的30组前瞻验证未达到召回≥95%、误报<10%。提示级98%召回和越界级90%精度也未通过。当前规则是候选预警，所有误差自动剔除均关闭。','',
        '## 冻结后的30组前瞻验证','',
        '30组是30个新构型组合，每组一个工况，主种子20261217及30个独立子种子。随机化几何、质量、推力、导轨、风和回收输入，风本身为定常。先保存规则指纹，再生成构型与OpenRocket参考结果。没有按结果挑样本，也没有用这30组改阈值。新旧模型使用相同输入配对。','',
        '| 模型 | 输出 | TP/FN/FP/TN | 提示召回及95%区间 | 误报率及95%区间 | 提示精度 |',
        '| --- | --- | --- | --- | --- | --- |']
    names={'legacy':'默认模型','crossflow':'可选横流'};labels={'apogee_label':'最高点','landing_label':'落点距离'}
    for model,m in prospective['models'].items():
        for label,row in m['outputs'].items():
            c=row['metrics']['notice']
            lines.append(f"| {names[model]} | {labels[label]} | {c['tp']}/{c['fn']}/{c['fp']}/{c['tn']} | {interval(c,'recall')} | {interval(c,'false_positive_rate')} | {percent(c['precision'])} |")
    lines+=['','区间为Wilson 95%。逐输出、逐级混淆矩阵、精度区间及按构型自助法2000次的区间，见[前瞻评估JSON](../validation/rules_v2/prospective_evaluation.json)。缺少阳性或没有预测阳性时相应指标记为null，不当作100%。30组样本的区间很宽。这里报告冻结规则在本批样本上的首次评估。','',
        '**默认模型按任一输出超差合并统计**，6组超差中检出4组、漏掉2组，另外24组中误报6组。召回率66.67%，误报率25.00%。范围和安全提示均未加入统计。','',
        '按[30组逐工况表](../validation/rules_v2/prospective_cases.csv)的编号后两位复核，最高点命中03、13，漏报30。落点距离命中03、05、13、26，漏报10、30。两项都误报了07、08、19、20、25、28。05和26仅在最高点上误报。','',
        '横流最高点因训练集中没有阳性，界面显示未评估。为计入漏报，表中按从未报警计，漏掉唯一的阳性03。横流落点对全部30组都提示，只有13超差，故召回100%同时误报100%。两者都没有实用的区分能力。','',
        '![30组前瞻ROC与冻结工作点](../validation/rules_v2/roc_prospective.png)','',
        '默认模型的越界候选在前瞻集上的最高点精度为2/7=28.57%，落点为4/6=66.67%。横流模型没有越界候选阳性。即使某个训练叶子看起来很准确，也不能据此剔除散布落点。','',
        '## 数据与标签','',
        '训练清单固定为15构型×3风速×2阻力模式，共90组，完整输入和OpenRocket 23.09参考值保存在[training_inputs.json](../validation/rules_v2/training_inputs.json)。[paired.csv](../validation/rules_v2/paired.csv)含90组×横流开关×A/B，共360行。B档才用于误差规则训练。A档单独验收。文件中保留构型编号、风速、导轨长、离轨速度/攻角、全程及首伞前最大攻角、风速比、最小静裕度、最大Mach、最大动压、攻角>5°持续时间和∫q·sinα dt。','',
        '按工况查阅[90组开发表](../validation/rules_v2/training_cases.csv)与[30组前瞻表](../validation/rules_v2/prospective_cases.csv)。每行并列B档两模型的特征、OpenRocket参考值、标签、分数和提示。开发表使用留出整个构型时的外层预测，前瞻表使用冻结树。`*_result`列中 TP 为命中，FN 为漏报，FP 为误报，TN 为正确未报。`*_label`中1表示超差，`*_notice`中1表示提示。未取得的风速比留空。','',
        '- 最高点在下式成立时标记超差 `abs(h_app-h_OR) > 0.05*h_OR`，参考高度必须>0。',
        '- 落点距离在下式成立时标记超差 `abs(R_app-R_OR) > max(5 m, 0.10*abs(R_OR))`，R取落点到发射点的水平距离。严格大于才为阳性。',
        '- 横向冲量代理量单位Pa·s，计算时未乘参考面积。主要特征积于离轨至首伞触发，另存全程持续时间和积分，避免回收段主导姿态诊断。',
        '- 用积分接受步及中点，阈值交叉按线性插值计时、q·sinα用梯形积分。图表输出采样不参与计算。',
        '- `scope`范围和`safety`安全规则不生成上述标签、不进入预警混淆矩阵。Mach≥0.8仍作为范围提示。','',
        f"训练输入指纹为`{rules['inputs_sha256']}`。特征数据指纹为`{rules['dataset_sha256']}`。规则指纹为`{rules['sha256']}`。文件还保存物理实现、原输入和参考引擎的SHA-256。首次冻结快照对应提交 `1860716`。后续将各次散布抽到的风传给预警层，导致 kernel.py 的文件指纹变化。本机新算的180行B档特征及标签与原快照逐行相同。",'',
        '## 横流采用验收','',
        '固定K=1.1，取自[Niskanen 2013 §3.2.1，式3.26–3.27](https://openrocket.sourceforge.net/techdoc.pdf)，采用`CN=K*A_plan/A_ref*sin²α`，作用点为侧投影面积形心。力与形心力矩同时加入。没有用任何对照或实飞数据拟合系数。轴向阻力和原阻尼不变。圆柱闭式解是`F=1.1*q*d*L*sinα*abs(sinα)`，形心在L/2。','',
        '| 档位 | 输出 | 旧中位误差 | 横流中位误差 | 最大退化/百分点 | >1百分点退化组数 |',
        '| --- | --- | ---: | ---: | ---: | ---: |']
    for mode,result in adoption['crossflow'].items():
        for key,m in result['metrics'].items():
            lines.append(f"| {mode} | {'最高点' if key=='apogee_relative_error' else '落点距离'} | {percent(m['median_before'])} | {percent(m['median_after'])} | {m['largest_regression_percentage_points']:.6g} | {len(m['regressions_over_one_point'])} |")
    lines+=['','落点配对退化使用`abs(R_app-R_OR)/max(abs(R_OR),50 m)`，在50 m以上等于普通相对误差。50 m以下对应5 m绝对标签门槛。米制误差和原始相对误差同时保留，避免零风分母接近0。A档离轨后攻角设为零，横流按定义不改变其轨迹。严格的“中位数下降且A/B都通过”不成立，未擅自放宽该门槛。','',
        f"零攻角A/B轨迹与旧模型数值一致、圆柱闭式力/力矩、开关迁移和积分计时均有独立单元检查。另选5构型×2风速×A/B共20次，改用DOP853、rtol=1e-10、atol=1e-12和最大步长0.005 s。最高点及落点的最大相对变化分别为{convergence_metrics['apogee_m']:.3g}、{convergence_metrics['distance_m']:.3g}。最大旋转步长/自然周期为{largest_step:.6f}，小于1/20。持续时间和冲量代理量变化上限分别为{convergence_metrics['alpha_over_5_duration_s']:.3g}、{convergence_metrics['lateral_impulse_proxy_pa_s']:.3g}（分母至少1）。原始结果见[convergence.json](../validation/rules_v2/convergence.json)。",'',
        '## 先查模型差异的结果','',
        '纯横流后最大落点误差仍在无导轨、8 m/s构型（匹配轴向Cd为16.03%，几何Cd为15.64%）。[OpenRocket 23.09对称体实现](https://github.com/openrocket/openrocket/blob/release-23.09/core/src/net/sf/openrocket/aerodynamics/barrowman/SymmetricComponentCalc.java)在Mach<0.05且攻角>45°时衰减附加体升力。[尾翼实现](https://github.com/openrocket/openrocket/blob/release-23.09/core/src/net/sf/openrocket/aerodynamics/barrowman/FinSetCalc.java)将法向力攻角限幅到20°。','',
        '开发用联合消融加入低速衰减、头锥正弦项和尾翼20°限幅，无导轨8 m/s匹配Cd的落点误差从16.03%降至3.77%，90组落点中位数降至3.01%。但仍有26组比旧模型退化>1个百分点，最大3.79个百分点，不能启用。联合消融只能证明这组差异有解释力，不能单独把改善归因于尾翼。结果见[finite_angle_adoption.json](../validation/rules_v2/finite_angle_adoption.json)。这些诊断在预警拟合前完成，生产开关只包含文献横流。','',
        '## 分组验证、ROC与可读阈值','',
        '固定CART深度2、叶子至少5例，未搜索超参数。外层留一构型产生评估预测。内层再留一构型选择阈值与训练中位数填补，外层构型标签不参与选阈值。候选工作点在内层召回≥95%下最小化误报，提示级要求98%，越界候选要求精度≥90%。这些训练约束不保证外层或前瞻验证达标。分数取带拉普拉斯平滑的叶子频数，未经概率校准。','',
        '| 模型 | 输出 | 外层召回 | 外层误报率 | 越界候选精度 |',
        '| --- | --- | ---: | ---: | ---: |']
    for model,outputs in training['models'].items():
        for label,result in outputs.items():
            c=result['nested_metrics']['notice'];precision=result['nested_metrics']['exceeded']['precision']
            lines.append(f"| {names[model]} | {labels[label]} | {percent(c['recall'])} | {percent(c['false_positive_rate'])} | {percent(precision)} |")
    lines+=['','横流训练集最高点没有阳性。落点只有无导轨构型的2个阳性。留出这个构型时，训练折没有阳性，不能从同构型的相关样本外推出95%召回。不能用随机划分隐藏这一问题。','',
        '![默认模型各特征ROC及分组工作点](../validation/rules_v2/roc_legacy.png)','',
        '![横流模型各特征ROC及分组工作点](../validation/rules_v2/roc_crossflow.png)','',
        '单特征ROC只是描述，未拿整表AUC作特征筛选再报告同表成绩。正反两个方向、全部阈值和AUC见[evaluation.json](../validation/rules_v2/evaluation.json)。表中按特征值递增方向计算AUC。','',
        '| 特征 | 默认最高点 | 默认落点 | 横流最高点 | 横流落点 |','| --- | ---: | ---: | ---: | ---: |']
    for key in rules['features']:
        values=[training['models'][m][label]['univariate_roc'][key]['increasing']['auc'] for m in ('legacy','crossflow') for label in ('apogee_label','landing_label')]
        title=METRICS.get(key,{'wind_m_s':('风速',''),'rail_length_m':('导轨长度','')}.get(key,(key,'')))[0]
        lines.append('| '+title+' | '+' | '.join('不可估计' if v is None else f'{v:.3f}' for v in values)+' |')
    lines+=['','### 实际触发条件与局限','',
        '在冻结树上，95%召回约束和98%提示约束选中了相同工作点。各自的选择仅使用开发集按构型留出的分数，先满足召回约束，再最小化误报。两个默认输出都在**离轨攻角大于约28.9259°**时提示。最高点和落点的分数阈值分别为0.125与0.375。持续时间没有入树，横向冲量只改变落点分数，分支两侧均达到提示线。原始精度的阈值和叶分数见[rules_v2.json](../validation/rules_v2/rules_v2.json)。','',
        '**静稳定裕度的数值局限。** 默认模型训练表中该特征介于1.9999999999999962和2.0 cal之间。最高点树的第二层在这个区间按浮点舍入差分裂，分数和越界候选缺少物理依据。该分裂不改变提示判断。默认模型前瞻30组的这一特征全部在训练范围外，仍全部计入最终成绩。保留冻结树和失败结果，未根据前瞻成绩删特征、改阈值或重抽样本。','',
        '横流最高点没有可用的分数阈值。横流落点的提示阈值约0.01163，等于最低叶分数，所有输入均触发。横流模型继续作为可选实验。','']
    lines+=['','## 公开实飞复核','',
        '逐一检查了[RocketPy示例目录](https://docs.rocketpy.org/en/latest/examples/index.html)在固定提交中的17份笔记本，其中12份调用 `SolidMotor`。这个计数符合“12/17”，但来源尚不能确认。完整的[17项核查表](../validation/rules_v2/rocketpy_examples.csv)列出每份笔记本的链接、Git文件指纹及复算状态。','',
        '12份中有3份能用本次适配器复算。另8份使用未适配的von Kármán头锥，其中Camões还涉及空气制动器。Valkyrie的笔记本调用动态风场，缺少该次发射的固定气象快照。余下5份使用其他动力模型。没有把外部模拟器的输出代入本程序充当实飞验证。','',
        '### 两次有高度时序的飞行','',
        '采用RocketPy固定提交`'+public['source_commit']+'`的[Bella Lui](https://docs.rocketpy.org/en/latest/examples/bella_lui_flight_sim.html)和[NDRT 2020](https://docs.rocketpy.org/en/latest/examples/ndrt_2020_flight_sim.html)。保留原始CSV、推力、ERA5天气、参数代码片段、MIT许可和每文件SHA-256。不调k、不拟合系数。使用独立适配器精确表达切线卵形头锥及文档给定惯量。生产界面没有增加该头锥形状。','',
        '| 飞行 | 模型 | 记录最高点/m | 本程序/m | 有符号误差 | 冻结预警 |','| --- | --- | ---: | ---: | ---: | --- |']
    for r in public['rows']:
        status='未评估' if not rules['models'][r['model']]['outputs']['apogee_label']['positives'] else ('提示' if r['frozen_apogee_notice'] else '未触发')
        lines.append(f"| {r['case']} | {names[r['model']]} | {r['measured_apogee_m']:.3f} | {r['apogee_m']:.3f} | {percent(r['signed_relative_error'])} | {status} |")
    lines+=['','两例的最高点误差都在5%以内。默认模型0/2误报的Wilson上界仍为65.76%，没有阳性可估计召回。横流最高点无可用规则。没有测绘落点，不能评价落点规则。输入可能由事后重建取得，ERA5提供再分析风场，缺少现场风场实测。这些是回顾性外推诊断，不能当作达到指标的证据。NDRT公布的73.316 kg·m²横向惯量明显偏离该尺寸下的简单质量分布，原值保留并明确标注，未调到有利结果。推力采用完整归档曲线，持续时间与Notebook截断值有差异。全部限制、输入、特征与结果见[public_flight_evaluation.json](../validation/rules_v2/public_flight_evaluation.json)。','',
        '[Rocket Flight Database v1.2](https://github.com/AidanSYu/rocket-flight-database/blob/main/README.md)有28个实飞条目，但README明确只纳入OpenRocket Plus误差≤10%的案例，且部分几何不随库分发，因此不用于证明总体准确率。上表只统计有高度时序且已复算的两例。','',
        '### 补充复核 · Valetudo 2019','',
        '圣保罗大学 Projeto Jupiter 的[公开记录](https://docs.rocketpy.org/en/latest/examples/valetudo_flight_sim.html)列出最高点860 m，落点距起点350.9 m。原始日志遗失，只留下汇总值。该记录由公开检索补入，不合并到前述两条时序记录或30组前瞻成绩。','',
        '| 模型 | 最高点/m | 最高点差 | 落点距离/m | 距离差 | 误差提示 |',
        '| --- | ---: | ---: | ---: | ---: | --- |']
    for r in supplement['rows']:
        notice='两项均漏报' if r['model']=='legacy' else '最高点未评估，落点提示'
        lines.append(f"| {names[r['model']]} | {r['apogee_m']:.2f} | {percent(r['apogee_relative_error'])} | {r['distance_m']:.2f} | {percent(r['landing_relative_error'])} | {notice} |")
    lines+=['','默认模型触发了适用范围提示，未触发任何误差预警。两项误差均超过各自标签界限。横流的落点提示对所有工况都触发，单例命中无法说明能区分风险。','',
        '复算沿用[固定版本笔记本]('+supplement['notebook']+')实际执行的标准大气和零风设定，未使用参数表中未生效的风速。缺少现场风记录，落点偏差无法单独归因于模型。沿用发布的轴向阻力表和惯量，回收延迟固定。归档曲线两端各补1微秒零值以满足输入格式，积分相对变化小于1e-8。详见[复算摘要](../validation/rules_v2/valetudo/summary.json)及[RocketPy许可](../validation/rules_v2/public_sources/LICENSE_RocketPy)。','',
        '## 产品行为与复现','',
        f"范围/安全/误差预警分开显示，每条规则有类别和提示或越界等级。只有已满足精度门槛的误差越界能据此排除落点。本版全部误差越界禁用。范围提示（含标定外推）保留显示，不因提示从椭圆剔除。默认示例{example['valid_landings']}/{example['numerical_landings']}有效（{percent(example['valid_fraction'])}），同时显示筛选和全部数值落点95%椭圆。二者重合，都覆盖{percent(example['valid_ellipse_coverage_all_landings'])}的数值落点。{example['warning_features_outside_training']}组有特征超出预警训练范围，其中{example['calibration_extrapolations']}组同时超出标定范围，误差提示{example['error_notices']}组。纳入资格不代表精度达标。",'',
        'CI重新生成固定90组的B档两模型特征，复算嵌套LOCO，要求召回和精度不低于基线、误报不高于基线，并保存生成表。当前基线本身未达目标，CI通过仅表示未退化，不表示发布门槛通过。','',
        '```sh','python -m unittest discover -s tests -p test_crossflow.py',
        'python -m tools.rules_dataset generate --workers 4',
        'python -m tools.rules_dataset adoption --data validation/reproduced-pairs/paired.json',
        '# 用归档特征重放冻结分析，将重算结果写到单独目录',
        'python -m tools.error_warning_fit --output validation/reproduced-fit',
        'python -m tools.evaluate_rules_v2 --output validation/reproduced-prospective.json',
        'python -m tools.public_flight_validation',
        'python -m tools.public_summary_validation',
        '# 由归档数据更新仓库中的逐工况表、验收报告及剔除开关记录',
        'python -m tools.render_rules_v2',
        'python -m tools.check_rules_baseline --workers 2',
        'python -m tools.run_example --output validation/end-to-end --trials 48 --workers 2 --with-diagnostic',
        '```','',
        '前瞻设计与参考生成脚本为`tools/prospective_rules.py`，默认拒绝覆盖已冻结设计/参考结果。重做OpenRocket参考需相同23.09 JAR，摘要哈希见清单，Java辅助程序为`tools/OpenRocketReference.java`。所有成绩以[acceptance.json](../validation/rules_v2/acceptance.json)记录的未通过状态为准。','']
    (ROOT/'docs/ERROR_WARNINGS_V2.md').write_text('\n'.join(lines),encoding='utf-8')


if __name__=='__main__':main()
