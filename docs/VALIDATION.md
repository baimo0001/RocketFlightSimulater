# 验证指南

本项目从三个层面验证仿真结果：解析算例、积分收敛以及与 OpenRocket 23.09 的同条件对照。

## 自动测试

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe validate_matrix.py
```

测试覆盖解析弹道、大气、质量与重心、结构及静稳定、事件定位、项目加载和报告导出。`validate_matrix.py` 计算 16 组工况，用两套积分步长和容差比较峰值、时长及事件顺序，输出 `validation/matrix.csv` 和 `validation/matrix.json`。

## OpenRocket 对照

可选验证需要 OpenRocket 23.09 和可用的 JDK 17 编译器。把下面的目录替换为你的安装目录：

```powershell
.\.venv\Scripts\python.exe verify_openrocket.py --install "<OpenRocket 安装目录>"
```

也可设置 `OPENROCKET_HOME`。安装目录应包含 `OpenRocket.jar`。路径中存在空格时加引号。如果使用 OpenRocket 自带的 Java 17 和 Eclipse Java 编译器，可通过 `--ecj "<编译器 JAR 路径>"` 编译适配器。加上 `--first` 仅计算基准工况。

默认生成 6 个工况，每组计算两次。第一种使用相同常数阻力系数，比较独立引擎对同一组假设的结果。第二种使用 OpenRocket 原生气动模型，评估模型选择对输出的影响。结果保存在 `validation/openrocket/comparison.csv`，各工况目录还包含时序和事件文件。

| 对照项 | 既有 6 组工况的结果 |
| --- | ---: |
| 同常数阻力系数，最高高度最大相对差 | 0.0086% |
| 同常数阻力系数，最大上升速度最大相对差 | 0.0027% |
| 原生气动与常数阻力模型，最高高度相对差 | 5.3%–36.6% |

这些差异量化的是计算实现和模型选择。真实飞行误差需要结合实际飞行记录评估。

## v1.4.0 的固定基准与几何模型

阶段0先用未修改的v1.3.0生成16组原工况及其细步长结果，并保留六组OpenRocket同Cd和原生气动结果。快照见 `tests/fixtures/legacy_v1_3_0_matrix.json`、`openrocket_23_09_six_cases.json`。统一内核后比较事件顺序、事件数值、峰值和发动机指标；缺少新字段的旧项目仍为常数Cd、k=1。

六组几何阻力对照均使用k=1，没有用高度或Cd轨迹拟合这些工况：

| 工况 | 原常数Cd最高点差 | 几何模型最高点差 | 逐时Cd加权相对RMSE |
| --- | ---: | ---: | ---: |
| baseline | 8.218% | 0.280% | 0.697% |
| light | 10.731% | 0.346% | 0.694% |
| heavy | 5.337% | 0.194% | 0.701% |
| low_drag | 36.608% | 0.280% | 0.697% |
| high_drag | 15.636% | 0.280% | 0.697% |
| altitude_2500 | 7.524% | 0.256% | 0.697% |

Cd比较在独立引擎的上升段时间网格上进行，跳过速度≤1m/s或未定义Cd的点；以速度平方为权重，RMSE除以同权重下的参考平均Cd。它强调有实际阻力作用的区段，不等同于各时刻的最大相对误差。最大绝对Cd差和比较点数也保存在原始汇总中。

运行 `verify_openrocket.py` 会同时导出每组的 `drag_comparison.csv` 和 `drag_comparison.png`，对照总Cd、摩擦、压差/波阻、底阻，方便定位分量差异。默认最高点目标为5%，可通过 `--aero-target` 设置；不通过则命令返回非零。`--java` 可指定JRE/JDK17可执行文件，`--ecj` 可指定Eclipse编译器JAR。

本地独立引擎结果见 [JSON](validation/v1.4.0-openrocket.json) 和 [CSV](validation/v1.4.0-openrocket.csv)。这些算例的最高马赫数仍在亚声速范围，不证明跨声速或任意几何的实飞精度。跨声速部分另有分量守恒、有限性和连续性检查。

阶段1用已知k加噪声及单点开伞尖峰验证Brent反演和加权曲线拟合；测试还覆盖列/单位转换、截断记录拒绝、取消、原始数据保存、跨模型重标定、A→B留出和双向留一。

另用未修改的v1.3.0正向求解器生成独立合成记录：真实k=1.35、采样间隔0.04s、高度噪声标准差0.08m及单点+800m气压尖峰，当前实现反演得到最高点法k=1.349883704、加权曲线法k=1.350005543。手动确认时钟与高度基准后的双向留一上升段RMSE为0.0757m和0.0806m；B记录改用自动起飞对齐时，RMSE增至3.1913m，说明最高点匹配不能验证时间对齐。详细记录见 [合成验收JSON](validation/v1.4.0-synthetic.json)。这些数值验证反演流程，不代表实际传感器或飞行精度。

本地以Python 3.13.17、NumPy 2.2.6、SciPy 1.15.3、Matplotlib 3.10.3运行 `python -m tools.ci_tests`，124项测试中122项通过、2项Windows绘制专项在macOS跳过；macOS的Tk界面测试按独立进程运行。另检查1000×650窗口下200%内容字号的字段可达性、运行按钮和深色外观。发布构建使用仓库固定依赖和Python 3.10/3.12，交由三平台CI验证。真实飞行的留一预测误差尚需独立实飞记录确认，方法见 [标定指南](CALIBRATION.md)。
