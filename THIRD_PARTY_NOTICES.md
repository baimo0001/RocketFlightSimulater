# 第三方软件与资料

本仓库原创代码和随附合成示例按根目录[MIT许可证](LICENSE)提供。外部依赖保留各自许可证，MIT声明不改变这些许可条款。

| 项目 | 用途 | 许可或原始说明 |
| --- | --- | --- |
| Python | 解释器与标准库 | [PSF许可](https://docs.python.org/3/license.html) |
| Tcl/Tk | 桌面窗口系统 | [Tcl/Tk许可](https://www.tcl-lang.org/software/tcltk/license.html) |
| NumPy | 数值数组 | [BSD-3-Clause](https://numpy.org/doc/stable/license.html) |
| SciPy | 积分与优化 | [BSD-3-Clause](https://scipy.org/about/) |
| defusedxml 0.7.1 | 有界ORK XML解析 | [PSF许可证副本](docs/licenses/defusedxml.txt) |
| Matplotlib | 曲线与报告 | [Matplotlib许可](https://matplotlib.org/stable/project/license.html) |
| PyInstaller | 桌面打包 | [GPL许可及bootloader例外](https://pyinstaller.org/en/stable/license.html) |
| OpenRocket 23.09 | 可选的外部对照引擎 | [GPL-3.0](https://github.com/openrocket/openrocket/blob/release-23.09/LICENSE.TXT)；引擎JAR不进入本仓库或桌面包 |

对照适配器通过外部引擎的公开Java接口运行，不修改其安装文件。Python气动关联式按Niskanen《OpenRocket技术文档》v13.05的公式独立编写，未把OpenRocket引擎源码加入应用。文档原件见[官方PDF](https://github.com/openrocket/openrocket/releases/download/OpenRocket_technical_documentation-v13.05/OpenRocket_technical_documentation-v13.05.pdf)。

非圆锥头锥的细长比3参考曲线源于Stoney的NASA TR-R-100（1961），数值点沿用OpenRocket 23.09所记录的该报告曲线数字化数据，并在代码中注明来源：[NASA记录19630004995](https://ntrs.nasa.gov/citations/19630004995)。模型差异和数据适用条件见[气动模型](docs/AERODYNAMICS.md)。这些曲线不是本项目的实飞测量。

公司标志的原始来源见[资产说明](rocket/assets/README.md)。桌面打包所用解释器与依赖还可能包含其自身的第三方许可，分发时应保留相应文件。

## 公开飞行和气象数据

研究复核使用 [RocketPy 固定版本示例](https://github.com/RocketPy-Team/RocketPy/tree/d703905101a7019ef54cc455af28d2dcff6b5dc2/docs/examples)。已归档资料的许可见 [RocketPy MIT](validation/rules_v2/public_sources/LICENSE_RocketPy)。新增记录卡保留各笔记本来源、文件指纹和用途。原始记录仍由来源方提供。

`validation/review/*_gfs.json` 来自 NCEP GFS 经 [Open-Meteo 历史预报接口](https://open-meteo.com/en/docs/historical-forecast-api) 提供的数据，仅保留对应日期的部分 UTC 小时。`valkyrie_era5.json` 使用 Copernicus Climate Change Service 的 ERA5 数据，经 [Open-Meteo 历史气象接口](https://open-meteo.com/en/docs/historical-weather-api) 获取。按 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) 标注，原请求地址保存在各文件中，移除了生成耗时字段。气象数据用于学术复算，风向转为局部水平速度分量，按时刻和高度插值。
