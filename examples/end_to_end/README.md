# 导入推力、标定与落点散布：公开合成示例

这套数据用于跑通软件流程，全部由固定种子的仿真和噪声生成，不是实测推力或实飞记录。文件按[MIT许可证](../../LICENSE)公开。

| 文件 | 内容 |
| --- | --- |
| `project_A.json`、`project_B.json` | 两次合成飞行的输入，起飞质量分别为0.245 kg、0.255 kg；初始k均为1 |
| `hx711_synthetic.csv` | 采集卡格式推力，含点火前后基线、采集段1和0.25 N零偏 |
| `thrust_si.csv` | 同一记录处理后的标准SI推力曲线，可直接导入 |
| `altimeter_A.csv`、`altimeter_B.csv` | 秒、米高度记录，含0.08 m标准差噪声和一个+600 m气压尖峰 |
| `dispersion.json` | 48次、种子7701、B档、平均风速0.5 m/s的入门设置 |
| `diagnostic_project.json`、`diagnostic_dispersion.json` | 单独的1 m导轨、8 m/s风预警演示，保留提示及全部落点 |
| `leave_one_out.json` | 对应项目和记录的双向留一清单，B次增加10 g载荷 |
| `metadata.json` | 已知k=1.3、生成种子、输入单位和生成条件 |

## 在界面中运行

1. 打开 `project_A.json`。在发动机页选择“导入推力记录”，导入 `hx711_synthetic.csv`；选择采集段1、未滤波牛顿列，去皮0.25 N，识别阈值0.1 N，起止时间留空。也可以直接导入 `thrust_si.csv`。
2. 运行仿真，检查推力曲线和飞行结果。初始k=1，尚未与高度记录拟合。
3. 打开“实飞标定”，载入 `altimeter_A.csv`，时间列选 `time_s`（秒），高度列选 `altitude_m`（米）。设置中值窗口5、点火时钟2 s和发射点高度基准100 m，使用最高点拟合。
4. 应用标定并另存项目。检查实测/仿真叠图，确认单点尖峰被滤掉；反推的k应在1.3附近。
5. 打开“落点散布”，载入 `dispersion.json`，运行并导出报告。k来自上一步保存的项目，k的相对标准差沿用标定估计值；先查看有效样本比例和全部数值落点范围，再查看有效样本椭圆。

入门项目使用3 m有效导轨，合成标定飞行风速为0.8 m/s，散布风速为0.5±0.05 m/s（均值±标准差）。回收改为燃尽后4.5 s触发、0.5 s充气，避免延迟至最高点之后的反向来流主导攻角读数。此延时仅为这组已给定推力和质量的合成案例设置，不能直接套用于别的发动机或箭体。规则阈值和标定包络检查保持默认。

48 次仅演示数据流。标定摘要另列各误差分量，传入散布的条件标准差只反映测量与峰值识别。

## 从源码一条命令运行

在仓库根目录、已安装依赖的Python环境中执行：

```sh
python -m tools.run_example --output validation/end-to-end --trials 48 --workers 2 --with-holdout --with-diagnostic
```

命令实际调用应用的CSV导入、标定、报告和多进程散布入口。输出 `summary.json`、`calibration/project.json`、高度叠图 `calibration/calibration.png`、入门散布报告 `dispersion/report.html`、独立预警报告 `diagnostic/report.html` 和双向留一结果 `holdout/leave_one_out.json`；不需要预警演示时省略 `--with-diagnostic`。

只运行标定时可用：

```sh
python app.py --project examples/end_to_end/project_A.json --thrust-csv examples/end_to_end/hx711_synthetic.csv --thrust-segment 1 --thrust-zero 0.25 --thrust-threshold 0.1 --calibrate examples/end_to_end/altimeter_A.csv --time-column time_s --altitude-column altitude_m --time-unit s --altitude-unit m --launch-time 2 --altitude-offset 100 --median-window 5 --export validation/example-calibration
```

随后以 `validation/example-calibration/project.json` 为输入运行散布，标定后的k会随项目继续使用：

```sh
python app.py --project validation/example-calibration/project.json --monte-carlo 48 --workers 2 --mc-config examples/end_to_end/dispersion.json --export validation/example-dispersion
```

## 生成条件与验收范围

生成器为 `tools/generate_example_data.py`。输入项目使用schema 2、圆锥头锥和等径箭身，可由已发布的v1.5.0读取。原始推力点、去皮设置和CSV来源哈希会保存在标定后的项目中。

```sh
python -m tools.generate_example_data --output validation/regenerated-example
```

数据由生产求解器生成，因此反推k和留一结果只检查流程、自洽性及噪声处理。独立方程、解析解和扩展构型对照见[验证指南](../../docs/VALIDATION.md)。生成的B记录使用不同载荷与独立噪声，留一清单保留各自项目，避免把质量变化误当成阻力变化。

## 当前研究分支的验收结果

合成真值为 1.3。最高点法得到 1.299625821。此示例已打开逐次敏感度比较，48 次都数值落地、通过范围硬条件且未触发敏感度提示。其中 32 次超出标定范围。标定范围与敏感度分别计数。

默认 48 次命令还运行 `risk_demo.json` 和 `risk_dispersion.json`，生成 `risk_demo/report.html`。此例有 34 个低敏感度、14 个触发提示、0 个未评估。构型来自开发集，只用于演示，不计入独立验证。

启用 `--with-diagnostic` 另跑专门的提示示例，`--with-holdout` 生成标定留一结果。旧版示例输出仍保存在 v2 目录，当前数字见[合成示例记录](../../validation/v2_diagnostics/tutorial.json)。
