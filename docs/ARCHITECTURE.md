# 共享内核与模型接口

`rocket/kernel.py::integrate_flight` 负责导轨约束、平移运动积分、推力节点切段、事件求根、回收切换和落地。普通仿真与每次蒙特卡洛试验都调用它。散布不保存绘图采样，物理模型和事件处理相同。

```mermaid
flowchart LR
  A[普通仿真 / run_project] --> K[共享 ENU 平移内核]
  B[落点散布 / 工作进程] --> K
  K --> M[FlightModels]
  M --> P[大气 at: 高度到密度/温度/声速]
  M --> W[风 velocity: 时间/位置到 ENU 风速]
  M --> D[气动 coefficients: Mach/Re/工作状态到 Cd 分量]
  M --> R[回收: 触发条件与阻力面积]
```

接口在 `rocket/models.py` 以 Protocol 定义。`StandardAtmosphere`、`ConstantWind`、`ConstantDrag` / `GeometryDrag` 和 `InstantParachute` 是当前实现。发动机仍通过 `motor.at(t)` 提供推力及剩余质量。普通仿真使用零风、竖直导轨，因此与原一维模型的物理条件相同。

`run_project(project, models=FlightModels(...))` 可替换单次运行的提供器。`run_dispersion(..., models_factory=factory)` 可替换工作进程中的模型；工厂接收项目与本次试验的环境，必须是可由 spawn 序列化的顶层函数。外部提供器不会作为 JSON 写入报告，带外部模型的结果也不会把旧标定标为当前模型的验证。

全局倍率 `body.drag_scale` 由内核统一应用：

`Cd_effective = k * Cd_model(Mach, Reynolds, powered)`

它缩放箭体模型的全部分量，不缩放降落伞 CdA。标定与具体气动实现分离，既能标定常数模型，也能标定几何模型。数据可复用；更换模型后应重新拟合 k，不能假定 k 的数值保持通用。

## 基准与兼容性

`tests/fixtures/legacy_v1_3_0_matrix.json` 来自未修改的 v1.3.0（提交 `04f5e4e`），包含原有16组工况的两套积分设置、输入、关键指标和事件。`openrocket_23_09_six_cases.json` 保留六组同 Cd 对照、原生气动对照和上升段轨迹，以及独立引擎 JAR 的 SHA-256。

`test_legacy_snapshots.py` 在每次回归中比较状态、事件顺序、事件数值、峰值及发动机指标。主指标相对容差为 1e-4，近零项另有绝对容差；六组同 Cd 独立引擎比较上限为0.1%。不需要安装 OpenRocket 即可运行这些固定基准。重新运行独立引擎的方法见 [验证说明](VALIDATION.md)。

项目仍为 `schema_version: 1`。缺少新字段的文件补为常数 Cd、k=1；加载和保存不改变旧项目的阻力含义。标定保存原始记录、处理结果、单位/列映射、时钟和高度基准、模型版本及项目指纹。模型版本或项目参数改变后，旧曲线拟合不再标为当前结果，原始数据仍可重新使用。
