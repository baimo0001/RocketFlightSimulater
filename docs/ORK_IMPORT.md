# OpenRocket导入与离线对照

当前源码通过 **文件 → 导入OpenRocket项目** 读取`.ork`，导入前显示兼容性报告；通过 **仿真 → ORK一键离线对照** 计算并叠加高度曲线。用户不需要安装OpenRocket或Java。这是v1.6.0之后的源码更新，尚未发布新版本安装包。

## MVP范围

| 项目 | 当前处理 |
| --- | --- |
| 圆锥、全抛物线、半椭球头锥 | 直接映射 |
| 连续等径箭身、单组梯形尾翼 | 直接映射，不支持自旋安装角 |
| 质量、重心 | 要求显式覆盖值；支持级/组件及同时覆盖子组件的质量和重心 |
| 横向惯量 | 按覆盖质量及几何作细圆筒近似，并报告 |
| 用户ENG、发动机延时 | 载入曲线与质量，按总冲比例消耗质量并报告 |
| 最高点、发动机延时、下降高度触发的伞 | 由Cd和直径计算CdA，采用源文件瞬时展开；首伞/主伞分别映射 |
| Ogive、Haack、幂级数、部分抛物线 | 拒绝，MVP不做等效头锥 |
| 椭圆/自由形尾翼、导向管/导轨按钮、收缩段 | 拒绝，MVP不做静默近似 |
| 多级、并联、助推器、吊舱、重复组件阵列 | 拒绝 |
| 材料密度重算、缺少质量/重心覆盖 | 拒绝，留待完整导入器支持 |
| 非零点火延时、非零高度触发延时、Cd覆盖、非ISA大气 | 拒绝 |

这遵循先支持覆盖质量与离线对照的MVP边界。应用自身支持收缩段不代表导入器已支持该字段。报告列出已映射、近似、丢弃、拒绝和待提供项目；覆盖评分按直接映射1、近似/丢弃0.5、拒绝/待提供0计分，只衡量字段覆盖，不表示物理准确率。

## 本机23.09字段核对

按文件头识别ZIP/XML，不依赖扩展名。ZIP须含唯一`rocket.ork`，不向磁盘解压；限制输入及总解压量24 MiB、128个压缩成员、256个组件、100000个时序点，defusedxml禁止DTD、实体和外部引用。

| 含义 | 实际字段与单位 |
| --- | --- |
| 头锥 | `nosecone/shape=conical/parabolic/ellipsoid`，全抛物线`shapeparameter=1`；`length/aftradius`为m |
| 尾翼 | `fincount/rootchord/tipchord/height/sweeplength/thickness/crosssection`，尺寸为m |
| 轴向位置 | `axialoffset method`，兼容旧`position type`；覆盖CG相对于组件前端 |
| 质量/CG覆盖 | `overridemass/overridecg/overridesubcomponentsmass/overridesubcomponentscg`，kg/m |
| 发动机 | `motormount/motor[@configid]`中的厂商、型号、尺寸、digest和delay，没有推力时序 |
| 回收 | `deployevent/deployaltitude/deploydelay/cd/diameter`；优先采用所选配置的`deploymentconfiguration` |
| 发射条件 | `launchrodlength`为m，`launchrodangle/launchroddirection`为度；5°倾角、30°方位的实际导轨轨迹已核对 |
| 参考摘要 | `flightdata`属性`maxaltitude/timetoapogee/maxvelocity/launchrodvelocity/flighttime` |
| 时序 | `databranch/@types`与`datapoint`；中文列名用本机导出、英文名用23.09语言资源核对 |

23.09舍入时序时间，重复时间保留最后状态。负时间、倒序、非有限高度和多分支拒绝。无落地事件时，飞行时间及落点距离为未取得；过期参考数据不用于离线对照，支持的构型仍可导入。

从本机`ExternalComponent.Finish`核对的九档粗糙度：

| finish字段 | μm |
| --- | ---: |
| rough | 500 |
| roughunfinished | 250 |
| unfinished | 150 |
| normal | 60 |
| smooth | 20 |
| optimum | 5 |
| polished | 2 |
| finishpolished | 0.5 |
| mirror | 0 |

组件表面处理不同时，单一粗糙度模型取最大值并报告近似。首个参考点的质量和CG与导入值比较，超过1%记为近似，超过2%明确要求复核。材料和外观不用于MVP质量重算。

## 发动机、环境和回收

多个保存配置可在导入时选择，命令行可用`--ork-simulation N`选择从1开始的序号。

界面和命令行会搜索 `~/Documents/RocketFlightSimulator/motors/*.eng`、旧目录 `~/Documents/NebulaRocket/motors/*.eng` 和 ORK 所在目录，按厂商、型号、直径和长度匹配；缺少或有多个候选时让用户选择。不同型号/尺寸拒绝；保留源digest，但不声称已复现其校验算法。没有分发ThrustCurve发动机库，夹具只用本项目合成推力。

导轨长度、倾角和方位取所选配置。对照用均匀风、风廓线指数0；湍流强度映射为OU阵风σ/均值，相关时间用项目默认值并报告近似。23.09样本未保存风向，导入取0°来向并说明，落点只比较距离。采用本程序B档、阻尼和ISA实现，不保证与参考引擎逐点一致。

伞CdA为`cd × π × diameter²/4`。两伞按触发顺序排列，主伞打开后保留首伞；不支持的触发组合拒绝。延时弹射从燃尽加发动机延时计算，再叠加开伞延时。

## 离线对照与复现

比较最高点、到顶时间、最大速度、离轨速度、完整飞行时间和落点距离。高度RMSE在共同时间区间用等间距网格计算，避免可变步长的权重偏差。导出高度叠图和残差图、指标CSV、叠图CSV、完整JSON及兼容性报告。落点相对差分母至少取1 m，防止近零距离放大比例。

```sh
python app.py --import-ork tests/fixtures/ork/baseline.ork --ork-engine tests/fixtures/ork/baseline/NebulaFixture.eng --compare-ork --export validation/ork-offline
python -m unittest discover -s tests -p test_ork.py -v
```

CI固定9个由OpenRocket 23.09原生求解器生成并保存时序的夹具，含一个纯XML、八个ZIP、三种头锥、长短头锥、3/4片尾翼、长导轨、倾斜导轨及被拒绝的收缩段。[清单与哈希](../tests/fixtures/ork/manifest.json)和[离线基线](../tests/fixtures/ork/baseline-comparison.json)在CI校验，不调用Java、不下载发动机库、不自动改写预期值。

原15种构型已全部生成ORK并检查：12种可导入，`two_lugs/tail_contraction/middle_contraction`拒绝；另增加倾斜导轨样本，见[16组迁移报告](validation/ork-coverage.json)。完整文件可由开发脚本重建，CI保持9个代表夹具。原在线脚本继续只作开发工具，OpenRocket/JDK不进入安装包。

```sh
python -m tools.build_ork_fixtures --all --java /path/to/java --jar /path/to/OpenRocket.jar --compiler /path/to/ecj.jar --projects validation/configuration-matrix --output validation/ork-fixtures
python -m tools.validate_ork_fixtures --fixtures validation/ork-fixtures --output validation/ork-coverage.json
```

生成器使用原生OpenRocket气动与质量模型，不调用旧对照中的自定义物理监听器。UUID、计算耗时等字段会随重新导出改变；哈希锁定已提交夹具，不要求不同机器重新生成字节相同的文件。
