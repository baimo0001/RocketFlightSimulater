# RocketFlightSimulator

一款中文桌面应用，提供 Windows 和 macOS 版，用于单级模型火箭的初步设计和飞行仿真。你可以在一个项目中编辑箭体与质量分布，输入发动机数据，检查结构与静稳定性，并查看从离轨到开伞、落地的计算结果。

![当前源码的火箭设计工作台：抛物线头锥与尾部收缩段](docs/images/workspace-current.png)

macOS设计界面，展示抛物线头锥与尾部收缩段；这些构型已纳入v1.6.0三个平台安装包。

v1.5 将普通仿真和落点散布统一到三维飞行内核，加入箭轴姿态、风廓线、可复现阵风和渐进双伞回收，并提供不依赖 OpenRocket 的独立物理核验，详见[更新说明](docs/releases/v1.5.0.md)。界面正文为13磅，支持内容字号放大和随系统启动的深浅外观，详见[界面说明](docs/UI.md)。

v1.6.0增加半椭圆/抛物线头锥和圆台收缩段安装包，见[构型说明](docs/CONFIGURATIONS.md)。新增[公开合成示例](examples/end_to_end/README.md)可跑通推力导入、标定、叠图和散布；完整沿革见[CHANGELOG](CHANGELOG.md)。

**[2.0.0 发布说明](docs/releases/v2.0.0.md)** · [平台自检](docs/V2_DISTRIBUTION.md) · [实飞数据卡](docs/FLIGHT_CARD.md)

2.0.0 提供 OpenRocket 23.09 兼容模式、模型分歧提示和桌面响应改进。12 次公开实飞中，v1.6.0 和本版标准 B 档的最高点绝对相对误差中位数均为 5.87%。只有一次确认落点，**落点精度未经实飞验证**。兼容模式带阵风的原生与转译对照中，落点最大相差约 2 米。详见[原判定](docs/V2_VALIDATION.md)、[事后诊断](docs/V2_POSTHOC.md)和[阵风及提示率复核](docs/V2_FOLLOWUP.md)。

新项目和散布默认采用标准 B 档，实验性横流默认关闭。A 档仅作快速预估，落点不可靠。也可选择整套兼容模型或 1.6 模型。[模型、差异和旧项目迁移](docs/V2_MODELS.md)说明三者的用途。[已发布的 v1.6.0](docs/releases/v1.6.0.md) 保留原实现。

单次仿真自动比较模型，散布可在“姿态与收敛”中开启逐次比较。**模型敏感度提示**表示同样的输入在不同模型下产生明显分歧，不用来预测实飞误差。[合成示例](examples/end_to_end/README.md)展示全部数值落点与低敏感度子集。范围、安全和标定外推单独列示。详见[规则说明](docs/VALIDITY.md)与[散布说明](docs/MONTE_CARLO.md)。

## 快速开始

下表列出当前源码构建的文件名。v1.6.0 及更早版本的已发布安装包仍使用 `NebulaRocket` 前缀，解压后请运行包内同名的应用程序。按系统选择便携包并解压。[GitHub Releases](https://github.com/baimo0001/RocketFlightSimulator/releases/latest)

| 系统 | 下载包 | 打开方式 |
| --- | --- | --- |
| Windows x64 | `RocketFlightSimulator-Windows-*.zip` | 运行 `RocketFlightSimulator.exe`，和同目录的 `_internal` 一起保留。 |
| macOS Apple 芯片 | `RocketFlightSimulator-macOS-arm64-*.zip` | 双击 `RocketFlightSimulator.app`。 |
| macOS Intel 芯片 | `RocketFlightSimulator-macOS-x86_64-*.zip` | 双击 `RocketFlightSimulator.app`。 |

macOS 包经过临时签名，尚未经过 Apple 公证。首次开启如遇到开发者验证提示，请校验下载包的 SHA-256 后，按 Apple 提供的单次授权步骤打开。[Apple 支持](https://support.apple.com/zh-cn/102445)

1. 应用会打开演示项目。点击右上角的 **运行仿真**。
2. 在 **飞行仿真 → 结果与曲线** 查看高度、速度、发动机曲线、静稳定和事件时间。
3. 点击 **保存** 生成可继续编辑的 JSON 项目。点击 **导出报告** 生成 HTML、PNG、CSV 和 JSON 文件。
4. 点击 **落点散布**，设置风和参数误差，运行可复现的多进程蒙特卡洛试验，查看落点图、95% 预测椭圆或小样本描述椭圆、开伞高度和敏感性。[散布功能使用指南](docs/MONTE_CARLO.md)
5. 在 **火箭设计 → 箭体** 选择“按几何与速度估算”，填写粗糙度、翼厚和截面，在结果页查看 **阻力分量**。旧项目继续使用常数 Cd、k=1。[气动模型](docs/AERODYNAMICS.md)
6. 点击 **实飞标定**，导入高度计 CSV，选择列、单位及滤波窗口；预览起飞与最高点，选择最高点或加权曲线拟合。只拟合全局倍率 `k`，`Cd有效 = k × Cd模型`，原始数据随项目保存。[实飞标定与留一验证](docs/CALIBRATION.md)

## 工作区

| 页面 | 用途 |
| --- | --- |
| 火箭设计 | 编辑头锥、箭身、尾翼和质量部件。侧视图标记重心和压心，选中组件时高亮对应部位。 |
| 发动机与配置 | 导入标准 CSV、HX711 采集卡实测 CSV、RASP `.eng` 推力曲线，或使用准稳态计算模式。 |
| 飞行仿真 | 设置发射海拔、导轨、回收与求解条件，查看飞行曲线、关键指标和事件。 |
| 落点散布窗口 | 独立后台运行随机试验，统计有效落点与失败次数，导出离线报告及可选地理文件。 |
| 场地规则/风速扫描 | 编辑警告和不通过阈值，查看随风速变化的轨迹指标及首个失败区间。 |
| ORK离线对照 | 导入支持的构型与保存时序，展示兼容性报告、六项指标和高度残差。 |
| 实飞标定窗口 | 导入与滤波高度记录，拟合 k，叠加实测/仿真曲线，保存和导出完整记录。 |

落点散布的试验与风场设置：

![落点散布：试验次数、随机种子与风场参数设置](docs/images/dispersion-settings.png)

实飞标定的记录导入与对齐界面（尚未载入高度计数据）：

![实飞标定：选择高度计记录、数据列、单位和对齐基准](docs/images/calibration.png)

`examples/` 包含 [推力曲线演示项目](examples/教学演示.json)、[内弹道演示项目](examples/内弹道演示.json) 和 [CSV 示例](examples/推力曲线示例.csv)。字段、单位和报告文件的详细说明见 [使用指南](docs/USAGE.md)。

## 从源码运行

在 Windows PowerShell 中进入项目目录，使用 Python 3.10 创建环境：

```powershell
py -3.10 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py
```

无界面复算并导出报告：

```powershell
.\.venv\Scripts\python.exe app.py --project examples/教学演示.json --run --export validation/demo-report
```

在 macOS 终端中使用带 Tkinter 的 Python 3.12：

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python app.py
```

开发、打包和改动提交说明见 [开发指南](docs/DEVELOPMENT.md)。测试方法与误差说明见 [验证指南](docs/VALIDATION.md)。

## 适用范围

普通仿真与落点散布共用三维平动和箭轴姿态内核。B 档积分无滚转五自由度，含气动和喷流阻尼。A 档使用有限转速的近似对齐。接口见[架构说明](docs/ARCHITECTURE.md)，方程与事件见[三维飞行说明](docs/THREE_DIMENSIONAL_FLIGHT.md)。

项目支持三种头锥、一个圆台收缩段及其后的等径段，保存为 schema 3，兼容 schema 1/2。质量与惯量取自部件输入。模型未包括地形、滚转、科氏力和多级。大攻角系数经过连续化，大攻角下的真实气动精度仍缺少验证。

v1.5.0外部对照中，3 m导轨的三个定常风工况落点差均小于5%，1 m导轨、8 m/s工况仍约差16.1%。扩展的15种构型、90次飞行对照与跨积分器检查见[验证记录](docs/VALIDATION.md)。v1.6.0已对这个短导轨强风工况做[分阶段根因分析](docs/SHORT_RAIL_DIAGNOSIS.md)，保留差距并标记为大攻角外推。

## 许可

原创代码与公开合成示例按[MIT许可证](LICENSE)提供，依赖及数值资料来源见[第三方说明](THIRD_PARTY_NOTICES.md)。
