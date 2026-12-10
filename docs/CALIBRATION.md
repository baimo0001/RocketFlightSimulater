# 实飞记录、k 标定与留一验证

先称量本次起飞质量，检查质量分项，并在发动机页导入采集卡实测推力。标定只调整一个无量纲全局倍率：`Cd有效 = k × Cd模型(Mach, Re)`。常数与几何模式都适用，不改变所选模型、几何、质量、推力或降落伞参数。

## 桌面流程

1. 点击“实飞标定”，导入高度计 CSV，在“记录与对齐”中选择时间与高度列。时间单位显示为自动识别、秒或毫秒，高度显示为自动识别、米、英尺或厘米。UTF-8（可带BOM）与GB18030编码、逗号/制表符/分号分隔均可。
2. 默认用5点中值滤波抑制短时气压尖峰，原始曲线同时保留。窗口可选1～51的奇数，1关闭滤波；应结合采样率选择，避免过度平滑。
3. 预览起飞和最高点。起飞检测寻找连续上升并回溯至地面噪声带；地面高度取起飞前中值，最高点取滤波曲线的内部峰值并要求存在一段下降。估计的起飞时刻可手动覆盖，曲线不会按最高点重新对齐。传感器延迟和较短的起飞前记录可能影响检测。
4. 在“拟合设置”中选择“最高点拟合”，以Brent法在给定 k 范围内求根，先检查可达区间和单调性。截断上升、无离轨、无最高点或无根时会说明原因，不返回边界值冒充成功。
5. “加权曲线拟合”先求最高点解，再最小化点火至实测最高点的加权高度残差。动力段权重1、燃尽后滑行段权重4，另按时间间隔加权，避免采样密度改变权重；只优化 k，不移动时间轴。
6. 核对“曲线对比”中的原始/滤波/仿真叠加图、残差，以及“标定摘要”中的最高点时间差和上升段均方根误差，再应用到主项目并保存。主项目在计算期间改变时，旧结果不能覆盖新参数；重新打开标定窗口会恢复已保存的列、单位、滤波、对齐与拟合设置。

只匹配最高点会把质量、推力、时钟、气压高度及模型误差吸收进 k，不能把它解释为独立测得的纯空气阻力。动力段残差有助于检查推力与质量，滑行段对阻力更敏感。

## 采集卡推力 CSV

可直接导入 HX711 上位机的 `elapsed_ms,raw_counts,net_counts,force_N,...,segment,...,kalman_force_N`。对话框明确选择采集段、原始/滤波牛顿列、去皮值、区间识别阈值和可选起止时间。多个采集段不会自动合并；计数列不能当作牛顿。

处理只做毫秒转秒、起点平移、指定去皮、负值归零和阈值以下首尾归零，不缩放推力。区间边界仍有明显推力时拒绝导入，避免静默截断燃烧。原始时序、原文件SHA-256和处理设置保存在项目的 `motor.measurement` 中。推进剂与发动机干质量需按实际情况填写。

## 命令行

```bash
python app.py --project rocket.json --calibrate flight.csv --time-column clock_ms --altitude-column height_ft --time-unit ms --altitude-unit ft --fit-method apogee --export validation/flight-A
python app.py --project rocket.json --calibrate flight.csv --fit-method curve --launch-time 12.4 --altitude-offset 326.8 --median-window 5 --export validation/curve-A
python app.py --project rocket.json --thrust-csv HX711.csv --thrust-segment 0 --thrust-zero 0 --thrust-threshold 0.1 --calibrate flight.csv --export validation/closed-loop
```

`--launch-time` 是已换算为秒的记录时钟时间，不是自动检测结果上的附加偏移。`--altitude-offset` 是已换算为米的地面高度，不是发射海拔参数。无单位后缀的自动识别列默认按 s/m 处理，务必检查实际单位。重复、倒退、非有限时间或高度会被拒绝。

JSON 项目同时保存原始高度数据、滤波结果、列/单位映射、时钟与高度基准、方法、权重、k范围、模型版本、原文件SHA-256和项目指纹。更换阻力模型后，可以从保存的原始记录重新标定，不必重新找到CSV文件；沿用的是数据，不保证原k数值通用。参数改变会让旧拟合退出当前对比结果，但不会删除记录。

## 留出与留一验证

用A记录拟合、B记录只预测：

```bash
python app.py --project rocket.json --calibrate flight-A.csv --validation-flight flight-B.csv --export validation/A-to-B
```

B不会参与k拟合。相同原文件SHA-256会被拒绝作为留出记录。B应独立核对时钟与高度基准；若两次质量或环境不同，使用各自的项目进行下述清单验证。

留一清单 `flights.json` 的相对路径以清单所在目录为基准：

```json
[
  {"project":"rocket-A.json","csv":"flight-A.csv","launch_time_s":12.4,"altitude_offset_m":326.8},
  {"project":"rocket-B.json","csv":"flight-B.csv","launch_time_s":8.1,"altitude_offset_m":327.2}
]
```

```bash
python app.py --leave-one-out flights.json --export validation/leave-one-out
```

每次只用其余N−1次飞行拟合一个共享k，再预测未参与拟合的记录；N=2时就是A→B与B→A。N>2时最小化训练集的最高点相对残差平方和。输出记录训练/留出文件SHA-256、k、最高点误差、时间差和上升段RMSE。此处假定各次使用相同阻力模型和可共享的k，各自质量、推力与环境在各自项目中给定。

目前验收采用已知k加噪声及开伞尖峰的合成数据，包含Brent、加权曲线、数据复用与双向留一检查。

当前源码标定后还保存该次飞行的最高点、最大Mach、最大动压和开伞前最大攻角包络。后续仿真超出观测上界时标记外推；旧标定缺少包络时显示未检查。场地规则的编辑不改变k标定签名。
