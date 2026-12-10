# 共享内核与模型接口

`rocket/kernel.py::integrate_flight` 负责导轨约束、三维平动和箭轴姿态、已知时刻切段、事件定位、回收切换和落地。`dynamics.py` 只含单次状态的标量物理运算；`dispersion.py` / `montecarlo.py` 负责抽样、并行、统计和停止判断。普通仿真与散布共用同一内核，紧凑输出只省去绘图采样。

```mermaid
flowchart LR
  A[普通仿真 / run_project] --> K[共享 ENU 平动与箭轴内核]
  B[落点散布 / 工作进程] --> K
  K --> M[FlightModels]
  M --> P[大气 at: 高度到密度/温度/声速]
  M --> W[风 velocity: 时间/位置到 ENU 风速]
  M --> D[气动 coeffs: Mach/Re/攻角到轴向系数、法向梯度、压心]
  M --> R[回收: 触发条件与阻力面积]
  M --> J[质量: 时间到质量、重心、横向惯量、质量流率]
```

接口在 `rocket/models.py` 定义；实现为 `StandardAtmosphere`、`ConstantWind` / `ProfileWind`、`ConstantDrag` / `GeometryDrag`、`MassModel`、`RecoverySystem`。旧 `coefficients` 和 `InstantParachute` 注入接口仍能使用。大气、风、回收与质量提供器不保存某次积分的可变状态，开伞记录由内核独立持有。

坐标、方程、状态机、A/B 定义和当前适用边界见 [三维内核说明](THREE_DIMENSIONAL_FLIGHT.md)。A 为相对气流准静态对齐，没有一阶时间常数；B 以轴向量和横向角速度积分，使用分组件线性气动阻尼和喷流阻尼。回收后切为点质量。风表插值和预先生成的 OU 实现不随 RHS 调用顺序改变。

`run_project(project, models=FlightModels(...))` 可替换单次运行的提供器。`run_dispersion(..., models_factory=factory)` 可替换工作进程中的模型；工厂接收项目与本次试验的环境，必须是可由 spawn 序列化的顶层函数。外部提供器不会作为 JSON 写入报告，带外部模型的结果也不会把旧标定标为当前模型的验证。

全局倍率 `body.drag_scale` 由内核统一应用：

`C_A_effective = k * C_A_model(Mach, Reynolds, alpha, powered)`

它仅缩放轴向阻力分量，不缩放法向力梯度、压心或降落伞 CdA。标定与具体模型分离，原始数据可复用；更换气动、姿态或风场后应重新拟合 k。`drag_scale_std` 可保存标定标准差，散布换算为相对 k 的倍率标准差。

## 基准与兼容性

`tests/fixtures/legacy_v1_3_0_matrix.json` 来自未修改的 v1.3.0（提交 `04f5e4e`），包含原有16组工况的两套积分设置、输入、关键指标和事件。`openrocket_23_09_six_cases.json` 保留六组同 Cd 对照、原生气动对照和上升段轨迹，以及独立引擎 JAR 的 SHA-256。

`test_legacy_snapshots.py` 在每次回归中比较状态、事件顺序、事件数值、峰值及发动机指标。主指标相对容差为 1e-4，近零项另有绝对容差；六组同 Cd 独立引擎比较上限为0.1%。不需要安装 OpenRocket 即可运行这些固定基准。重新运行独立引擎的方法见 [验证说明](VALIDATION.md)。

v1.6.0保存为 `schema_version: 3`。schema 1的缺失字段补成固定箭轴、固定重力、零风和瞬时单伞；schema 1/2均补入圆锥、无收缩段几何默认值。旧字段与标定原始记录保留，迁移后仍走同一内核。新建项目采用A准静态、随高度重力、幂律风场及渐进单伞；有风A/B扫描决定散布默认B，默认上限2000次，最少1000个有效样本后才检查提前停止。散布配置整体保存在项目 `montecarlo` 分组。几何定义与兼容范围见[构型说明](CONFIGURATIONS.md)。
