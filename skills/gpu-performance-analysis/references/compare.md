# 轮次配对工具

[compare.py](../scripts/compare.py) 使用 Python 3.9+ 标准库，只读 UTF-8 逗号分隔表（可带 BOM），向标准输出写 JSON。输入为每轮汇总值，原始帧有效性、时间戳单位、采样窗、交错顺序与功耗须另验。工具不连接 GPU。

## PowerShell 复现

```powershell
$skill = "$HOME/.agents/skills/gpu-performance-analysis"
python -B "$skill/scripts/test_compare.py" -v
# 从含有该组历史样本的项目根目录运行，其他项目替换为各自的计时和遥测表。
$m = 'temp/rendering-closure/M5'
$r = python -B "$skill/scripts/compare.py" "$m/timing-01/results.csv" --clocks "$m/clocks.csv" --baseline C --rounds 1 2 3 --tolerance 0.05 | ConvertFrom-Json
if ($LASTEXITCODE -ne 0) { throw "compare failed ($LASTEXITCODE)" }
$r.groups | Select-Object case,candidate,n,clock_counts,@{n='paired_ms';e={$_.delta_all_rounds.frame_median_ms.median}}
$r.groups | Where-Object { $_.case -eq '06_pbr-1080-3' -and $_.candidate -eq 'D0' } | ConvertTo-Json -Depth 8
```

该 M5 样本有 60 条计时和 60 条遥测，4 个场景各有 4 个候选与 C 比较，16 组各 3 轮。默认筛查 48 对中 47 对不匹配，0 对缺失，仅 `06_pbr-2160-3` 的 D0 第 1 轮在阈值内。`06_pbr-1080-3` 的 D0 三轮帧中位数差依次为 −0.711360、−0.505632、−1.130720 ms，中位差 −0.711360 ms，p95 差却全部为正。三轮均有时钟差异，不能据此断言同频加速。缺失情形由[自动测试](../scripts/test_compare.py)构造。

其他字段举例（按实际表头替换）

```powershell
python -B "$skill/scripts/compare.py" timing.csv --keys scene iteration variant --baseline A --metrics gpu_p50 gpu_p95 --rounds 1 2 3 --clocks states.csv --clock-case scene --clock-keys iteration variant --state-cols state core_mhz mem_mhz --strict-clocks
```

## 输入与判读

- `--keys` 依次为场景、轮次和路径，默认 `case round path`。键去除首尾空白后按字符串精确匹配。每个场景至少一个基线和一个候选，每种路径每轮恰好一行。默认使用全表轮次并集，按字符串排序。用 `--rounds` 给定完整标签及顺序以检测整轮缺失。完全缺失的场景或候选须对照实验清单检查。
- `--metrics` 指定一个或多个非负有限数值列，默认 `frame_median_ms frame_p95_ms frame_stddev_ms`。也可传入 `Lighting_median_ms Lighting_p95_ms FillThroughLighting_median_ms cpuEndSubmitCommit_median_ms` 等。只选原始统计值。每轮 `pairs[].delta` 为候选减基线，`delta_all_rounds` 汇总全部轮差的中位数、极值、未缩放 MAD 及总体标准差。输入标准差的差与轮差标准差分别表示帧内波动变化和轮间离散度。工具不会剔除错档轮次或重建帧级分布。
- 遥测默认按 `scene` 和 `run`（如 `1-D10Cluster`，按首个连字符拆分）关联。可用 `--clock-case`、`--run` 改名或用 `--clock-keys` 拆成两列。`--state-cols` 默认为 `pstate graphics memory`。频率为同单位正数，状态忽略大小写。P-state 不同或任一频率 `abs(候选−基线)/基线 > tolerance` 即标为 `mismatch`。默认 0.05 是可调筛查值，无普适硬件含义。`within_tolerance` 只说明给定快照符合阈值。
- 未传遥测、缺行或状态值为空、`NA`、`N/A`、`[N/A]`、`UNKNOWN` 时标为 `missing`。同时存在已知差异时仍列在 `clock.mismatch`。逐对保留两侧读数，按场景与候选统计 `clock_counts`，未出现的类别计数为零。`unused_clock_rows` 记录多余遥测行数。遥测表必须含映射列，同一键多次采样须先按窗口汇总。
- 返回码 `0` 表示分析成功，`2` 表示参数、文件、CSV、重复键、计时缺配或非法数值等错误，错误写 stderr。`--strict-clocks` 下任一配对缺失或错档仍输出报告并返回 `3`。返回码不表示性能验收通过。
