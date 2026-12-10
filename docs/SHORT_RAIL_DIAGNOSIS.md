# 1 m导轨、8 m/s定常风：落点差的来源

本次保留v1.5.0的原始工况：2 cal初始静裕度、1 m有效导轨、8 m/s定常北风、常数轴向Cd=0.5、B档、最高点后0.5 s瞬时开伞。重新运行未修改的OpenRocket 23.09引擎及现有内核，复现落点距离差16.104%。没有调k或改输入去缩小差距，OpenRocket也不作为实飞真值。

原始输入、参考文件哈希、数值结果和消融值见[诊断JSON](validation/short-rail-diagnosis.json)，可复现输入见[项目](validation/short-rail-project.json)及[参考引擎参数](validation/short-rail-reference.properties)。

![离轨后攻角与全程北向位移](validation/short-rail-diagnosis.png)

## 首先检查模型是否仍适用

本程序离轨地速11.6131 m/s、相对空气攻角34.5621°，风速比8/11.6131=0.68888。夹角也可独立用竖直导轨的`atan2(8, 11.6131)`得到。最大Mach为0.232775，初始静裕度2 cal；本例的主要越界量是攻角，而非马赫数或静裕度。v1.6.0会同时显示低离轨速度、过大风速比和攻角外推提示。

静裕度为正不能消除这一问题。离轨后0.25005 s，参考引擎记录攻角25.09°、压心位置0.57258 m；本程序的小迎角压心固定为0.62954 m。到0.50005 s，参考引擎攻角约0.178°，压心回到0.62890 m附近。大攻角期间两套法向力、压心和阻尼处理不同，不能只凭零迎角静裕度判断转动响应一致。

## 用带方向的位移分解差距

北向为正，风吹向南。两边落点都在南侧，故落点距离差与北向坐标差的绝对值一致。

| 量 | 本程序 | OpenRocket 23.09 |
| --- | ---: | ---: |
| 最高点 / m | 221.036 | 231.596 |
| 开伞时刻 / s | 7.26640 | 7.46400 |
| 开伞高度 / m | 219.863 | 230.221 |
| 开伞位置（北）/ m | 91.0604 | 56.9000 |
| 开伞北向速度 / m/s | 8.74415 | 4.94672 |
| 落地时刻 / s | 51.8710 | 53.9216 |
| 落点（北）/ m | -260.457 | -310.451 |

北向落点差49.9939 m可写为三个带符号项：

| 项 | 差值 / m | 含义 |
| --- | ---: | --- |
| 开伞前的位置差 | +34.1604 | 开伞时本程序已更靠北 |
| 风速乘伞降时长差 | +14.8238 | 本程序伞降时间更短，向南漂移更少 |
| 伞降相对风速度的瞬态余项 | +1.0097 | 尚未随风运动时的水平减速差 |

这是轨迹的代数分解，不是三个互相独立的因果百分比。前两项占坐标差约98%，而伞降时间也受到开伞前高度和速度影响，因此主要差异在开伞前已经形成。

## 控制变量检查

| 只改一项 | 本程序落点（北）变化 / m | 与参考的落点距离差 |
| --- | ---: | ---: |
| 改为DOP853，rtol=1e-11、atol=1e-13、最大步长0.01 s | -0.0000000103 | 16.104% |
| 伞降只保留伞CdA，去掉箭体CdA | +1.2241 | 16.498% |
| 气动俯仰阻尼乘0.5 | +8.3550 | 18.795% |
| 气动俯仰阻尼乘2 | -15.2447 | 11.193% |
| 去掉喷流阻尼 | +1.0928 | 16.456% |

积分精度不是这约50 m差距的来源。箭体CdA仅为伞CdA的约0.682%，去掉后差距反而略增，也不能解释主要差距。俯仰阻尼敏感性明显，但这些倍率只是诊断扰动，不是拟合出来的修正，也不能证明只改阻尼就能得到真实轨迹。

另用独立写出的二维二次阻力伞降方程、DOP853积分，分别从两边各自的开伞位置与速度启动，不调用生产内核的受力或回收函数。使用相同大气密度模型，本程序落点复算残差约2.2e-9 m，参考落点残差约0.268 m。参考水平速度由开伞前位置作局部三次拟合得到，将拟合窗口从0.02 s缩至0.01 s，复算落点只变约1.3e-8 m。此核对把主要疑点收窄到开伞前轨迹，不能独立证明任何一边的真实气动精度。

## 结论与复现

这组工况进入了线性模型未经验证的大攻角范围，开伞前姿态及法向气动响应差异是主要待改进项；固定压心与气动阻尼均有证据需要进一步核验。当前证据尚不能把它们的作用完全分离，更不能把软件间16.1%的距离差直接当成实飞误差。v1.6.0保留原轨迹，将该工况列为外推诊断并给出发射条件提示。

复现需本地OpenRocket 23.09 JAR和JDK 17或更新版本。以下为macOS/Linux shell示例，替换JAR路径；Windows的Java类路径分隔符改为分号：

```sh
mkdir -p validation/short-rail-reference
javac --release 17 -encoding UTF-8 -cp /path/to/OpenRocket.jar -d validation/short-rail-reference tools/OpenRocketReference.java
cp docs/validation/short-rail-reference.properties validation/short-rail-reference/input.properties
java -Djava.awt.headless=true -Dfile.encoding=UTF-8 --add-opens=java.base/java.lang=ALL-UNNAMED -cp 'validation/short-rail-reference:/path/to/OpenRocket.jar' OpenRocketReference validation/short-rail-reference/input.properties validation/short-rail-reference
python -m tools.diagnose_short_rail --reference validation/short-rail-reference --output validation/short-rail
```

脚本生成诊断JSON、全程CSV、输入项目和曲线图。参考引擎单独安装，未随本程序分发。
