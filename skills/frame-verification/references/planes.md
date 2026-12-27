# 原始平面对拍

在技能目录运行，依赖 Python 3.9+ 与 NumPy。`A` 是基线目录，`B` 是候选目录，`masks/material` 是独立导出的逐帧材质掩码前缀。以下容差仅示范语法，验收前按资源单位定值。

```bash
python scripts/plane_diff.py A B --plane depth --expect-seq 1000,1001
python scripts/plane_diff.py A B --plane normal --valid depth --expect-seq 1000,1001
python scripts/plane_diff.py A B --plane payload --valid depth --expect-seq 1000,1001
python scripts/plane_diff.py A B --plane hdr --atol 1e-4 --rtol 1e-5 --expect-seq 1000,1001
python scripts/plane_diff.py A B --plane hdr --scope masks/material --atol 1e-4 --expect-seq 1000,1001
python scripts/plane_diff.py A B --plane mv --atol 0.01 --temporal-atol 0.01 --expect-seq 1000,1001
python scripts/plane_diff.py A B --plane final --atol 1 --expect-seq 1000,1001
python -B -m unittest discover -s tests -v
```

## 输入与单位

每个前缀独立提供 `<prefix>_frame<seq>.bin` 和 `<prefix>_meta.json`。小端、行主序、紧密交错，无头、无行填充。例子为线性 HDR。

```json
{"width":1920,"height":1080,"format":"RGBA16_SFLOAT","frames":[1000,1001],"semantics":"linear scene color before tonemap"}
```

精确匹配前缀与整数 seq。`9` 与 `09` 同时出现算重复。每侧声明和文件必须一一对应，两侧尺寸、格式、语义和 seq 集合须一致。可选 `sha256` 为完整的十进制 seq 字符串到小写哈希的映射。用 `--expect-seq` 固定全量清单，避免两侧同时漏采。语义缺省时人工核实通道、坐标系、采样阶段和单位。

| 格式 | 比较数值 |
| --- | --- |
| R、RG、RGB、RGBA 加 `16_SFLOAT` 或 `32_SFLOAT`，以及 `D32_SFLOAT` | 浮点原值，含 alpha。HDR 不裁亮部、不做色调映射。设备深度保留原编码 |
| 上述颜色布局加 `8_SNORM`、`16_SNORM`、`8_UNORM` 或 `16_UNORM` | 归一化分量。八面体法线比较编码分量，若验角度须按项目轴序解码后另测 |
| `R8`、`RGBA8`、`BGRA8` | 原始 0 到 255 码值 |
| `ClosureBase16`、`BYTES4/8/12/16/24/32/64`（如 `BYTES16`），颜色布局加 `8_UINT` 或 `16_UINT` | 逐字节或整数精确比较，禁用容差与时域增量。先消除未定义填充，字段含义由采集端定义 |

## 判据与复验

- `--valid depth` 分别读取两侧同号单通道资源，大于 `--valid-gt`（默认 0）为有效，适用于反向深度清零。其他约定可导出 R8 有效掩码。有效区不一致或为空即失败，仅对交集统计误差。掩码非有限值属于输入错误。
- 默认每个有效分量要求 `abs(B-A) <= atol + rtol * abs(A)`，两容差默认零。逐帧 JSON 报最大绝对差、MAE、RMSE（有限有效像素所有分量）、两侧非有限像素数与超差像素数。任一通道超差计一个像素。有效区出现 NaN 或 Inf 一律失败，即使两侧字节相同。
- `--scope` 读同尺寸同 seq 的单通道掩码，大于零为作用域。每帧有效区内须域内有超差、域外零超差。掩码从独立材质 ID 或预定义区域产生，禁止从被测差异倒推。先验关断与基线等价，再做强度、粗糙度或光向的单变量对照。单独验证非目标材质、深度与法线，结合线性 HDR 判断亮部，最终帧检查显示结果。若后处理扩散，按采样半径预定义对应阶段的范围。
- `--temporal-atol` 在逐帧中性对拍之外，对连续两帧共同有效位置比较两组有符号增量 `B[t]-B[t-1]` 与 `A[t]-A[t-1]`，仅用绝对容差，至少两帧，不能与 `--scope` 同用。固定时钟、相机轨迹、抖动序列、预热和历史重置时刻。分别覆盖静止、运动、遮挡显露和切镜。核对 MV 方向、单位和抖动补偿。此项检测同屏位置时域差异，物体跟踪误差需另按 MV 重投影并剔除遮挡。
- 退出码 `0` 全部通过，`1` 数值、有效区或作用域判据失败，`2` 参数或输入错误。保留 stdout JSON、命令和采集条件，任一必测平面未通过均不得宣布整组通过。
