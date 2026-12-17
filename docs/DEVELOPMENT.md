# 开发指南

Python 入口是 `app.py`。Windows 和 macOS 图形界面使用 Tkinter/ttk，绘图使用 Matplotlib，数值计算使用 NumPy 和 SciPy。图形界面和命令行共用计算入口。

普通仿真和落点散布都调用 `kernel.py`，`spatial.py` 仅适配散布输入输出。`dispersion.py` 负责抽样和spawn进程池，`dispersion_stats.py` 负责统计，`dispersion_report.py` 负责导出，`dispersion_ui.py` 负责Tk交互。入口在参数解析前调用 `multiprocessing.freeze_support()`；不能将线程中的GUI对象传入工作进程。GUI回归在所有平台逐测试独立进程执行，`tools/smoke_package.py` 还会检查冻结程序的1/2进程复现和真实落点窗口。

可用 `python -m tools.benchmark_dispersion --trials 1000 --workers 4 --output validation/mc-benchmark` 测量完整GUI运行。记录包含计算耗时、连同绘图导出的总耗时及10ms心跳实际间隔；窗口需先映射所有者再创建Toplevel，避免截图或测量时被主窗遮挡。保留异常轮次，不只发布最好的一次。

| 路径 | 职责 |
| --- | --- |
| `rocket/gui.py`、`rocket/ui_style.py` | 中文界面、组件编辑、主题与图表交互 |
| `rocket/plot_view.py` | 后台绘制曲线，向 Tk 提交完整图像，保留图表导航 |
| `rocket/project.py` | 项目格式、参数校验、文件加载与保存 |
| `rocket/pipeline.py` | 运行一次仿真并返回输入快照、分析及飞行结果 |
| `rocket/flight.py`、`rocket/spatial.py` | 普通仿真与散布的兼容入口 |
| `rocket/kernel.py`、`rocket/dynamics.py` | 共用事件积分、平动及箭轴姿态方程 |
| `rocket/environment.py`、`rocket/wind.py`、`rocket/mass.py`、`rocket/recovery.py` | 环境、风场、质量惯量与回收接口 |
| `rocket/geometry.py`、`rocket/aerodynamics.py`、`rocket/analysis.py` | 共用外形、气动关联式、静稳定与结构校核 |
| `rocket/report.py` | PNG、CSV、JSON 和 HTML 报告 |
| `tests/`、`tools/` | 回归测试与外部对照适配器 |

## 验证改动

```powershell
.\.venv\Scripts\python.exe -m tools.ci_tests
.\.venv\Scripts\python.exe validate_matrix.py
```

图形界面测试请在可以创建 Tk 窗口的桌面环境运行。改动涉及项目格式时，用旧项目和新增示例各验证一次打开、运行、保存与再次打开。修改计算模块时，在提交说明中列明模型假设、输入和预期误差。报告问题时可附去除个人路径、备注和实验数据后的最小示例。

## 测量界面速度

在空闲桌面上分别运行以下命令，每次返回一条 JSON 记录：

```powershell
.\.venv\Scripts\python.exe -m tools.benchmark_desktop startup
.\.venv\Scripts\python.exe -m tools.benchmark_desktop interaction
```

比较版本时使用同一个脚本，分别从对应源码目录启动，并把 `PYTHONPATH` 设置为该目录。顺序交替，每版每个场景至少保留 7 轮，比较中位数。启动计时从 Python 入口开始到主窗口可见；交互记录包括参数读取、12 次切页、15 次连续缩放、仿真出图和发动机页首次打开。后台绘图期间测量 Tk 事件间隔，以观察界面停顿。源码测速不包含解释器与打包程序的引导时间。

交互脚本使用与入口相同的 Windows DPI 感知和窗口显示步骤；高 DPI 下不能用虚拟化后的界面代替实际程序测量。完整数据见 [1.2.2 测速记录](releases/v1.2.2-performance.json)。Tk 窗口只在主线程操作，绘图与导出共用一个后台执行器；改动线程或退出路径时，应保留工作线程垃圾回收、窗口关闭后的已确认导出、隐藏页停止重试及 DPI 变化的回归验证。

Tk 图片样式的中心区域会被平铺，不能依赖极小图片充当可自由缩放的背景。标签页背景应使用足够大的纯色区域，同时显式设置较小的最小宽高，保持标签按内容布局。`test_notebook_repaint_cost_stays_close_to_native_tk` 将真实窗口的重复重绘与原生 Tk 元素比较，防止这类底层绘制开销被 Python 回调分析遗漏。

## 构建 Windows 便携包

按 README 建好环境，然后安装打包工具：

```powershell
.\.venv\Scripts\python.exe -m pip install pyinstaller
.\build.ps1
```

可用 `-Python` 指定另一个环境的 Python 可执行文件。构建输出为 `dist/RocketFlightSimulator/`。分发时压缩整个目录。发布前应将其复制到另一目录，再用其中的 EXE 打开示例、运行仿真并导出报告。

## 构建 macOS 便携包

使用与目标芯片架构一致的 Python 3.12。运行 `python3.12 -m tkinter` 可检查 Tkinter 是否可用。配置好 README 中的虚拟环境后执行：

```bash
.venv/bin/python -m pip install pyinstaller==6.22.3
bash build_macos.sh
.venv/bin/python tools/smoke_package.py release/RocketFlightSimulator-macOS-*.zip
```

构建生成 `dist/RocketFlightSimulator.app` 及对应架构的 ZIP。发布流程分别在 Windows、macOS Apple 芯片和 macOS Intel 运行器上打包。每份 ZIP 都会在解压后启动应用，打开四个示例，验证四个曲线页及报告导出；同时核对文档副本、许可证和公开合成数据的导入、标定及散布流程。

提交内容以源码、公开示例、文档和测试为主。`.gitignore` 已忽略构建产物、虚拟环境、运行日志和本地验证输出。

## 发布版本

先更新 `rocket/__init__.py` 的版本号和 `docs/releases/vX.Y.Z.md`，合并到主分支后，在 GitHub Actions 的 **Desktop release → Run workflow** 选择 `main` 并填写对应 `release_tag`（如 `v1.6.0`）。留空时只构建。正式发布会在三个原生平台完成全部回归、数值矩阵和解压启动检查，再创建指向本次主分支提交的版本标签与 GitHub Release，上传三个安装包、源码和 SHA-256 清单。版本不匹配或已有标签指向其他提交时拒绝发布。也保留直接推送版本标签触发的发布方式。

也可以在合并后创建指向当前main提交的`release/vX.Y.Z`分支请求发布。发布任务校验分支名、源码版本及main提交完全一致，再创建标签和Release；其他`release/**`分支只构建。此入口与手动发布共用全部原生测试和打包检查。
