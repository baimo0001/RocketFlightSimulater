# RocketFlightSimulator V2.0.0 补充复核 · 阵风、提示频率与桌面响应

2026 年 12 月 17 日，候选版暂不放行。这里列的是事后诊断。保留[原验收](V2_VALIDATION.md)、[上一份附录](V2_POSTHOC.md)和[冻结记录](../validation/v2_release/protocol.json)。本轮未重新拟合阈值、重跑独立集或改变物理模型。标准模式带阵风时发现积分重复，已修复重试逻辑。旧内核的审计与当前源码放行分开执行。新数据存放在 [followup](../validation/v2_diagnostics/followup/)。

## 发布定位与证据边界

- **软件间一致性。** 兼容模式在原先独立的 60 个构型、120 个工况上，对 OpenRocket 23.09 的二维位置相对差 P95 为 0.498%，最大 0.970%。最高点相对差 P95 为 0.263%。部署后同状态回放的时间差 P95 为 0.0161 秒，最大 0.0325 秒。整程时长差 P95 为 0.1397 秒，单列保留。
- **实飞。** [同样 12 份公开记录](../validation/v2_diagnostics/paired_flights.csv)中，旧版和标准 B 档最高点绝对相对误差中位数分别为 5.86914%、5.86870%。两中位数之差为 −0.000445 个百分点，按记录配对重抽样的 95% 区间为 −0.288 到 +0.00028 个百分点。未观察到改善，亦未做预设等效性检验。只有一份确认落点，距离原要求的五份还差四份。未估计实际落点精度。
- **标定。** 1 米噪声档追加部分为 9,386/10,000，合并首批为 9,856/10,500，即 93.87%，Wilson 95% 区间 93.39%～94.31%。区间与事后参考带相交，但整体低于标称 95%。[各档原始及合并结果](../validation/v2_diagnostics/coverage.json)均保留。
- **性能。** 原先同机、恒定风、常数阻力教学示例的单次与批量吞吐均提高到约 2.13 倍。不能外推到带阵风的路径。模型敏感度只作提示，不剔除样本。

## 标准 B 档全阵风对照

在原 1,000 个索引上仅将模式统一为标准 B 档、开启阵风，保留构型、环境和种子。每个构型单独核对输入指纹。检查终止状态、事件顺序和完整结果的有限性，位置差用水平向量长度和最高点高度差，时间用总时间差。截断样本没有落地坐标，只参与其余检查。沿用位置 1 毫米、时间 1 毫秒的事后协议，不对数值取整后再判定。

修复重试后，arm64 原生和 Rosetta 转译 x86_64 各完成 1,000 组。两端均为 956 组正常落地、44 组按设定截断。终止状态和事件顺序逐组一致。同一 arm64 二进制再运行 1,000 组，两个结果 CSV 的 SHA-256 相同。原跨架构容差下仍有 759 组超限，按修订条件为 0 组。

| 指标 | 可比数 | 绝对差 P95 | 最大绝对差 | 修订后超限 |
| --- | ---: | ---: | ---: | ---: |
| 水平位置（毫米） | 956 | 0.014495 | 0.029567 | 0 |
| 最高点（毫米） | 1,000 | 0.001047 | 0.004084 | 0 |
| 总时长（毫秒） | 1,000 | 0.000331 | 0.000848 | 0 |

见[架构间数据](../validation/v2_diagnostics/followup/standard_parity.json)和[同一二进制重复结果](../validation/v2_diagnostics/followup/standard_same_binary.json)。这项试验只覆盖一台 Apple Silicon Mac，Windows 和 Intel Mac 实机尚未验证。

### 编号 444 的确定性重试缺陷

- 旧 arm64 批处理在该索引处不能完成。另以单进程复现后，对旧逻辑加观测上限。从 1.5 秒起的积分阶段，步长请求为 0.00800509939174077 秒，观测最大单步为 0.00800515625964948 秒，超过检查上限约 56.87 纳秒。该步始于 5.37343 秒。16 次连续重试的 1,830 步时间网格指纹完全相同。旧转译版同一工况正常结束。
- 旧逻辑取请求步长和新上限的较小者。两者相等时重试不会改变输入。新逻辑保留原来的周期判据。当新上限已经更小时直接取新上限，否则将请求步长减半。重试前允许取消。单阶段最多收紧 16 次，仍超限则报告错误，禁止接受超限结果。未改动兼容模式专用末段步进器。
- 只在[诊断程序](../tools/v2_retry_replay.py)里重现旧决定，并在重复时退出。修复后编号 444 两端均正常落地，水平位置差 0.01353 毫米，高度差 0.000172 毫米，时长差 0.000035 毫秒。见 [arm64](../validation/v2_diagnostics/followup/retry_arm.json) 和 [x86_64](../validation/v2_diagnostics/followup/retry_x86.json) 记录。
- [旧内核原文](../validation/v2_diagnostics/followup/original/kernel.py.txt)的 SHA-256 与原协议一致。原先的独立对照、混合套件、微扰和开发集提示率对应修复前内核。原始结果按原协议归档。现在 `tools.v2_audit --require-pass` 会再检查在用源码，`source_changes` 只列出 `rocket/kernel.py`，该项也会阻止发布。不能把新版本标为通过旧协议。

## 兼容模式的跨架构差异

以下数据来自同一台 Apple Silicon Mac 的 arm64 原生环境和 Rosetta x86_64 转译环境，均为 Python 3.12.11、NumPy 1.26.4、SciPy 1.14.1。未涵盖 Intel Mac 实机或 Windows。此前混合套件在两个环境内分别重复 1,000 项，完整序列化结果与表格逐字节相同。跨环境不承诺逐位相同。

原 1,000 组混合测试有 100 组开启阵风，恰好全部采用兼容模式。95 组落地，90 组进入完全开伞的专用末段，以下比较限于这 90 组。其余 10 组保留在[原清单](../validation/v2_diagnostics/arch_control.csv)。固定 50 毫秒和 25 毫秒的同网格对照仅用于诊断。步长减半在 arm64 上可使结果移动约 0.30 米，不能据此认定已经收敛。保持原步进器。

### 同一架构上只扰动入口位置

对每个工况用独立子流生成 32 个方向。将三个独立标准正态数归一化，使位移长度恒为 4×10⁻⁷ 米。时刻、速度、气象、完全开伞状态保持不变。90 次零扰动对照均逐字节复现原时间和状态序列。跨架构实际入口位置差中位数为 5.72×10⁻⁷ 米，最大 4.235×10⁻⁶ 米，且伴有速度和时刻差。

| 比较 | 水平位置差 >1 毫米 | 中位数 | P95 | 最大值 | 总时间差 >1 毫秒 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 跨架构原始 | 53/90（58.89%） | 0.170 米 | 1.193 米 | 1.968 米 | 38/90 |
| 原生机随机位移 | 1,547/2,880（53.72%） | 0.089 米 | 1.212 米 | 2.887 米 | 1,239/2,880 |

[逐次数据](../validation/v2_diagnostics/followup/fp_arm.csv)及[汇总](../validation/v2_diagnostics/followup/perturbation.json)。按 90 个工况做 10,000 次配对自助抽样，每次保留同一工况的全部方向。位置超限率之差为 −5.17 个百分点，95% 区间 −10.00 到 −1.15。时间超限率差 +0.80 个百分点，区间 −6.28 到 +7.81。两个位置差经验分布的最大纵向间距为 0.1955。

原先超限的 53 组，位置扰动后平均有 91.21% 的方向超限。其余 37 组的 1,184 次扰动无一超限。每组随机抽一个方向组成 90 次比较，重复抽取时最大值的中央 95% 范围为 1.372～2.887 米。观察到的放大量级可以复现，但两组超限率有差异，也没有事先规定等效界值。2.887 米来自人为施加扰动，不可写成跨平台实测最大值。

### 实际入口替换与逐步核对

在原生端逐项替换转译端记录的入口绝对时刻、三维位置和速度，穷举 8 种组合。各分量均来自同一工况。保持已完全开伞的阶段。两个环境各自的原始终点都经还原验证。

| 用转译端替换的量 | 相对原生结果超出 1 毫米 | 相对转译结果超出 1 毫米 | 与转译结果完全相同的终点 |
| --- | ---: | ---: | ---: |
| 无 | 0 | 53 | 0 |
| 时刻 | 51 | 53 | 0 |
| 位置 | 49 | 53 | 0 |
| 速度 | 53 | 51 | 0 |
| 时刻、位置和速度 | 53 | 11 | 53 |

[全部组合](../validation/v2_diagnostics/followup/transfer.csv)中，同时替换三项后相对转译结果仍有 11/90 组水平差超过 1 毫米，最大 1.079 米。时间差仍有 5 组超过 1 毫秒。样本 933 由 214 步变为 220 步，终点和时刻与转译端完全一致。超限数的变化受非线性影响，不能拆成简单的贡献比例。

**更正记录。** 首次交换绝对时刻时保留了原生端的开伞时间。时间向前移动时，首次求值可能回到开伞前或尚未充满的状态。此前得到的 36/90 作废。[未同步时钟的记录](../validation/v2_diagnostics/followup/transfer_unaligned.csv)仅供追溯。主结果按完整充气状态重新计算。未换时刻的四种组合逐项不变，原始扰动试验不受影响。

沿转译端的 13,131 个末段时间和状态逐点重算，3,502 个加速度向量存在浮点差异，最大模差 2.44×10⁻¹⁴ m/s²。其中 3,470 个状态同时有风分量差异，另 32 个伴随密度或重力差异。质量和已展开的阻力面积乘积全部相同。两端从共同入口分别步进，55 组最先在加速度出现差异，35 组完全相同。强制采用同一串加速度后，90 组的每步时刻、三维位置和速度以及终点全部一致。结果支持自适应步进会放大极小输入差异，入口及步进中都能引入扰动。分量同时不同不代表已证明某个底层数学函数是唯一原因。见[逐组核对](../validation/v2_diagnostics/followup/step_trace.csv)。

### 浮点合并选项

项目的 [Cython 构建脚本](../tools/build_native.py)已指定 `-ffp-contract=off`。两端在独立目录显式传入相同参数并强制重编，100 个带阵风输入均复现各自旧端点，90 组入口差未消失。运行时记录显示每端均有 **0/100** 使用该扩展。阵风走变风路径，所以这次编译没有覆盖实际执行的数值代码，也未重编 Python、NumPy、SciPy 或系统数学库。该实验不能排除依赖库中的浮点差异。


## 模型敏感度提示有多常见

在原开发集和扩展开发集各 60 个构型上统计，每个构型 6 组。对齐 720 个输入指纹，复用已归档的兼容模式结果，并另抽 6 组复算核对。其余三种模式和阻尼组合各跑一次。四种组合均有 720 个完整结果。未动用封存的独立集。

模式比较以标准 B 档为基准。阻尼比较在指定模式内以线性气动阻尼为基准。最高点相对差严格超过 5% 触发高度提示，水平二维距离差严格超过 5 米与基准水平距离 10% 中的较大者触发位置提示。5% 与 12 份公开记录的 5.87% 处于同一量级，后者包含输入、测量和模型误差，未单独量出输入不确定度。位置阈值没有足够的实飞依据。出现率不代表实飞误差率、召回率或安全概率。

### 总体出现率

| 比较 | 提示数 / 可评估数 | 出现率 | 按构型重抽样的 95% 区间 |
| --- | ---: | ---: | ---: |
| 标准与兼容 · 最高点 | 222/720 | 30.83% | 27.64%～34.03% |
| 标准与兼容 · 二维位置 | 404/720 | 56.11% | 51.81%～60.28% |
| 标准模式内切换阻尼 · 最高点 | 0/720 | 0% | 全零样本不估计 |
| 标准模式内切换阻尼 · 二维位置 | 3/720 | 0.42% | 0.00%～0.97% |
| 兼容模式内切换阻尼 · 最高点 | 33/720 | 4.58% | 2.92%～6.53% |
| 兼容模式内切换阻尼 · 二维位置 | 32/720 | 4.44% | 2.92%～6.25% |
| 任一提示，每个模式分别统计 | 406/720 | 56.39% | 52.08%～60.56% |

两个模式下触发任一提示的是同一批 406 组。比较两个模式时，222 个高度提示都伴随位置提示。加上阻尼比较，各自新增 2 组。自助法在两个开发集内分别按构型有放回抽样，保留同一构型全部工况，重复 10,000 次。区间描述这批构型的变化，不代表用户总体。

### 按相同的标准 B 档离轨攻角分层

以下分组均使用未舍入角度，区间含下限、不含上限。表中每格为提示次数，同一行使用同一个分母。两列“阻尼”内的顺序均为最高点、二维位置。

| 离轨攻角 | 分母 | 模式高度 | 模式位置 | 标准阻尼（高、位） | 兼容阻尼（高、位） | 任一提示 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| <12° | 114 | 0 | 1 | 0、1 | 0、1 | 2（1.75%） |
| 12°～15° | 60 | 0 | 7 | 0、0 | 0、0 | 7（11.67%） |
| 15°～20° | 84 | 0 | 16 | 0、1 | 0、1 | 17（20.24%） |
| 20°～25° | 98 | 0 | 44 | 0、0 | 0、0 | 44（44.90%） |
| 25°～30° | 94 | 22 | 72 | 0、0 | 0、0 | 72（76.60%） |
| 30°～40° | 125 | 66 | 119 | 0、0 | 5、3 | 119（95.20%） |
| ≥40° | 145 | 134 | 145 | 0、1 | 28、27 | 145（100%） |

**如何读这个结果。** 720 组中有 364 组在 25° 及以上，336/364（92.31%）触发提示。20° 以下仅 26/258（10.08%）。20° 到 25° 一档为 44/98（44.90%）。故总体过半与这批压力测试的构成有关，不能预期日常使用也会有一半触发。频率值得复核，当前没有依据把某档频率硬调到指定比例。

标准模式内切换阻尼的高度相对差 P95 为 1.50%，最大 4.72%，零次超过 5%。位置差与该项门槛的比值中位数为 0.267，P95 为 0.656。兼容模式在高攻角下存在少数很大的分歧，例如 development_25_4 的两种阻尼结果分别为 19.64 和 133.06 米，较小的线性阻尼基准使相对差达到 577%。该值表达模型选择的影响，不说明哪一项更接近实飞。

[全部配对结果](../validation/v2_diagnostics/followup/notices.csv)与[各档次数和区间](../validation/v2_diagnostics/followup/notice_rates.csv)可复算。应用散布报告按用户选择的主模式分组。改用兼容 B 档自身的离轨攻角时有 6 组换档，[按主模式重算的分层表](../validation/v2_diagnostics/followup/notice_rates_primary.csv)单列。合计不变。原 48 次教学示例为 0/48，敏感度示例为 14/48。未开启比较的示例显示未评估。


## 桌面响应、启动和更名验证

窗口可见后在后台加载计算模块与绘图字体。沿用同一个教学项目，启动后 500 毫秒触发首次修改，再测 20 次。计时包含计算与渲染，模型比较完成时间另列。单位为毫秒。

| 批次 | 首次预览 | 首次完整图表 | 预览 P95 | 完整图表 P95 | 含模型比较 P95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| [改动前](../validation/v2_diagnostics/curves.json) | 180.7 | 352.2 | 97.4 | 281.3 | 742.6 |
| [后台预热首批](../validation/v2_diagnostics/followup/original/curves_warmup.json) | 162.7 | 356.3 | 168.7 | 403.4 | 875.0 |
| [更名后复测](../validation/v2_diagnostics/followup/curves_warmup.json) | 77.9 | 260.6 | 95.3 | 286.7 | 721.8 |

两批预热试验都没有遗漏预览，也没有超过 200 毫秒的主线程停顿。两次计时一过一未过，尚不能确认在不同负载下稳定达标。没有用较快的一批覆盖原记录。

同一 Mac 上用相同启动命令、应用路径和示例连续启动 6 次。[改名后本批](../validation/v2_diagnostics/followup/startup.json)首次 0.910 秒，后 5 次中位数 0.933 秒，范围 0.806～1.523 秒。没有重启或清空系统缓存，系统校验耗时无法单独辨认。[上一批数据](../validation/v2_diagnostics/followup/original/startup.json)同时保留。

[本机测试包](../validation/v2_diagnostics/followup/package.json)运行版本号仍为 1.6.0。校验了更名后的 macOS 应用、签名、窗口标题、四个示例、导出报告、标定和散布。日志中有 macOS 沙盒扩展警告，测试命令成功结束。候选分支回归记录共 305 项通过、2 项仅限 Windows 的测试跳过。核心和界面用例均在更名后复测。未发布候选安装包。

### 更名后的补充检查

本地测试集有 255 项核心测试、52 项界面测试。第一次从标准输入启动，macOS 的子进程无法导入父脚本，7 项报错。随后使用模块入口重跑涉及进程池的 3 个测试模块，18 项均通过。按用例去重后合计 305 项通过、2 项仅适用于 Windows 的界面测试跳过。未更改模拟程序来规避测试。

同一教学项目用标准 B 档、3 米/秒恒定风、4 个工作进程、种子 12345，关闭自动停止。完成 5,000 次散布，错误 0 次。[本次进程及直接子进程的 RSS 峰值](../validation/v2_diagnostics/followup/memory_after_rename.json)为 365.7 MiB，[早前记录](../validation/v2_release/benchmarks/memory.json)为 454.2 MiB。约每 200 毫秒采样，共享页可能重复计入，采样间的更高峰值也可能遗漏。本次与核心测试同时运行，不用于判断耗时。两次记录均未预先指定内存上限，不能据此判定达到内存目标。

[PR #5 的三平台验证](https://github.com/baimo0001/RocketFlightSimulator/actions/runs/49952308936)使用提交 d27c811，在 Windows x64、macOS arm64 与 macOS x86_64 完成回归、打包和启动。该分支与本地 V2 候选源码不同，发布步骤已跳过。V2 的 Windows 和 Intel Mac 一致性仍待复核。

## 如何复核

在仓库根目录运行。只读复核不访问 OpenRocket，不重新评估独立样本。第一条命令检查本次补充数据内部一致性，第二条核对冻结协议和当前源码，保留拒绝放行的退出码 2。

```sh
python -m tools.v2_followup_audit
python -m tools.v2_audit --require-pass
```

### 新建标准 B 档全阵风记录

以下命令对每台待测机器执行，输出放到独立目录。两次运行需使用同一二进制和相同的输入。比较时，1,000 个详细输出哈希、CSV 全部字节和跨环境容差分开检查。旧混合套件仍可省略 `--profile` 独立运行。

```sh
mkdir -p review
python -m tools.v2_invariants review/first.csv --profile standard-gust --workers 2 --detailed
python -m tools.v2_invariants review/repeat.csv --profile standard-gust --workers 2 --detailed
python -m tools.v2_revised_checks review/first.csv review/repeat.csv review/same.json --reference validation/v2_diagnostics/followup/standard_arm.csv
python -m tools.v2_standard_gust validation/v2_diagnostics/followup/standard_arm.csv review/first.csv review/cross.json
python -m tools.v2_retry_replay review/retry.json
```

### 兼容模式数值对照

本轮的微扰与开发集统计采用修复重试逻辑之前的源码。若需还原，单独解压副本，仅在副本内用 `validation/v2_diagnostics/followup/original/kernel.py.txt` 替换 `rocket/kernel.py`。原内核在原生架构的全阵风用例 444 可能无法退出，不要用它重跑全阵风套件。编译记录见 [builds.json](../validation/v2_diagnostics/followup/builds.json)。分别在原生和转译环境强制构建，使用各自的 Python 与依赖。下列两条采集命令分别在原生、转译环境执行，数据汇集到同一复核目录。

```sh
d=validation/v2_diagnostics
CFLAGS=-ffp-contract=off python tools/build_native.py build_ext --inplace --force
python -m tools.v2_entry_perturbation review/fp_arm.json --capture "$d/parity/first.csv" --perturb
python -m tools.v2_entry_perturbation review/fp_x86.json --capture "$d/parity/rosetta1.csv"
```

在转译端运行下面的命令，保存各步记录用于同状态检查。

```sh
python -m tools.v2_step_trace review/fp_x86.json review/trace.json.gz
```

在原生端汇总，并按组回放。

```sh
python -m tools.v2_entry_perturbation review/perturbation.json --summarize review/fp_arm.json review/fp_x86.json validation/v2_diagnostics/arch_control.csv
python -m tools.v2_entry_transfer review/fp_arm.json review/fp_x86.json review/transfer.json
python -m tools.v2_step_trace review/fp_x86.json review/trace.json.gz --local review/fp_arm.json --out review/step_trace.json
```

### 提示率和界面

只统计已归档的配对结果时，可直接把第一行的输出换成 `validation/v2_diagnostics/followup/notices.csv` 作为后两行的输入。曲线计时用 v1.6.0 标签中的教学项目。启动计时须在同一安装路径上使用同一测试包。只有能查到中间有过真实系统重启时，最后一条命令才会记录重启后本系列首次观测。脚本不会重启电脑、清理缓存或推断系统是否执行了签名校验。

```sh
python -m tools.v2_notice_cohort review/notices.csv --workers 3
python -m tools.v2_notice_rates review/notices.csv review/rates.json
python -m tools.v2_notice_rates review/notices.csv review/primary.json --primary-angle
python -m tools.v2_curve_timing "$V16/examples/教学演示.json" review/curves.json
python -m tools.v2_startup_series "$APP" review/start.json
python -m tools.v2_startup_series "$APP" review/reboot.json --after-reboot-of review/start.json
```

