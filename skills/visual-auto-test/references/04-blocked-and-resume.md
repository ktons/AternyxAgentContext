# Blocked 证据包协议与 Agent-in-the-loop 续跑闭环

自动化测试最昂贵的成本从来不是写脚本，而是**失败排障、弹窗适配与资产维护**。本框架将“失败”本身定义为一等公民协议，使人类工程师与 AI Agent 能够以同一套结构化证据完成「**运行 → 阻断 → 看图补资产 → 原地续跑**」的自愈闭环。

## 1. 标准阻断原因码（`reason_code`）

所有阻断必须归类到有限、可机读的原因码集合，禁止只抛模糊文本异常：

| `reason_code` | 含义 | 典型自愈动作 |
|---|---|---|
| `UNEXPECTED_SCREEN` | 当前画面既不匹配 `expect_screen`，也未命中任何已注册 `Overlay` | 看现场整帧：若是新弹窗补 `overlay.yaml`；若是页面改版补/调 `screen.yaml` |
| `ACTION_NO_EFFECT` | 动作发出后在预算内画面无有效变化（疑似坐标偏移、按钮灰显、吞点） | 看动作前后帧与点击落点叠加图：修正 `area.rect` / `anchor` 或前置条件 |
| `CONVERGENCE_TIMEOUT` | 画面有变化但超时未收敛到目标态（慢加载、新中间页、异常报错） | 看最后一帧与 Trace：补充中间态或延长合法收敛超时，或定位真实 App Bug |
| `OVERLAY_LOOP` | 同一或多种 Overlay 连续抢占超上限，无法彻底消除 | 检查弹窗关闭按钮位置/动画或权限循环，更新 `overlay.yaml` |
| `RECOVER_EXHAUSTED` | 归位步数耗尽仍未能回到目标 `anchor_screen` | 补充未知页面对应的 `recover.yaml` 规则或调整升级重启策略 |
| `ASSERTION_FAILED` | 视觉断言或只读内部探针交叉验证失败（疑似真实业务缺陷） | 核对视觉帧与探针快照：确认为真实 Bug 则保留证据并 `skip`/`abort` |
| `ENV_OR_APP_CRASH` | 进程退出、设备掉线、取帧失败或黑屏死锁 | 采集崩溃日志/环境状态，重启环境后按 Checkpoint 续跑 |

---

## 2. Blocked 证据包标准目录结构

每次触发 `Blocked`，流控层冻结现场并在 `<artifacts_dir>/blocked/<run_id>/<blocked_id>/` 下生成自包含证据包：

```text
blocked/<run_id>/<blocked_id>/
├── bundle.json                 # 符合 templates/blocked-bundle.schema.json 的主元数据
├── checkpoint.json             # 精确续跑断点快照（供 Suite Orchestrator resume 消费）
├── current_frame.png           # 触发阻断时的原始整帧截图
├── annotated_frame.png         # 可选：叠加了预期 Area 框、上次点击点与匹配分数的标注图
├── crops/                      # 候选 Area 的原图与模板并排裁剪图（便于一眼判别阈值/改版）
│   └── <screen_id>__<area_id>.png
├── trace/                      # 阻断前最近 N 步的帧序列与动作日志（来自 Layer 3 环形缓冲）
│   ├── trace.jsonl
│   └── frame_<seq>.png
└── probe_snapshot.json         # 可选：若挂载了 Layer 4/5b 只读探针，附带内部态快照与异常指标
```

`bundle.json` 必须包含：
- 运行定位：`run_id`、`blocked_id`、`timestamp_utc`、`suite_id`、`case_id`、`route_id`、`state_id`、`phase`。
- 诊断核心：`reason_code`、`summary`、`expected`（预期 Screen/Area/断言）、`observed`（Top-K 候选 Screen 匹配分、各 Area 得分、OCR 文本、动作前后 `visual_delta`）。
- 资产溯源：当前生效的 `asset_digest`（资产文件哈希清单），确保续跑前可核验资产是否已更新。
- 推荐处理提示：`suggested_actions`（如 `add_overlay` / `update_screen_template` / `adjust_area_rect` / `investigate_app_bug`）。

完整 JSON Schema 见 [templates/blocked-bundle.schema.json](../templates/blocked-bundle.schema.json)。

---

## 3. Suite 阻断策略（`pause` / `skip` / `abort`）

Layer 6 编排层根据 `suite.yaml` 或用例覆盖配置决定遇到 `Blocked` 后的行为：

- **`pause`（人机/Agent 协同默认模式）**：
  - 写入 `bundle.json` 与 `checkpoint.json`，将运行状态置为 `PAUSED_ON_BLOCKED`；
  - 保持被测 App 现场存活（若环境支持），以特定退出码（约定 `20`）交出控制权给上层调度器或 AI Agent。
- **`skip`（无人值守长跑模式）**：
  - 落盘完整证据包并将本用例标记为 `BLOCKED_SKIPPED`；
  - 调用 `Recover` 尝试归位环境，归位成功则继续执行下一个用例（避免单点阻断导致整夜回归停摆）。
- **`abort`（关键冒烟门禁模式）**：
  - 落盘证据包并立即中止整个套件，返回失败退出码。

---

## 4. Checkpoint 断点与原地续跑语义

`checkpoint.json` 记录套件与状态机的可恢复位置：
- `suite_id`、`completed_cases`（已完结用例及结论）、`current_case_id`；
- `route_id`、`state_id`、`attempt_count`；
- `resume_mode`：
  - `retry_current_state`（原地重试当前状态，适用于补了新 Overlay 或修正当前页识别/点击区域）；
  - `restart_current_case`（先归位再重跑当前用例，适用于现场已偏离不可原地恢复）；
  - `skip_current_case`（将当前阻断用例记为确认跳过，从下一个用例继续）。

---

## 5. Agent-in-the-loop 自愈闭环流程

```text
  [1. 运行 Suite] ──正常──▶ [输出报告]
        │
     命中 Blocked (exit=20, 产出 bundle.json + checkpoint.json + 截图)
        ▼
  [2. Agent 读取证据包]
     - 读 bundle.json (reason_code, expected, observed Top-K 分数)
     - 看 current_frame.png / annotated_frame.png / crops/*
     - 必要时查 trace.jsonl 与 probe_snapshot.json
        ▼
  [3. 分类决策]
     ├─ 资产缺口（新弹窗 / UI 微调 / 区域偏移 / 缺归位规则）
     │     └─▶ 仅修改对应 YAML / 补充模板图（不改执行器代码）
     │         └─▶ 运行 scripts/validate_assets.py 静态校验通过
     │             └─▶ 携带 checkpoint.json 原地 Resume ──▶ 回到 [1]
     │
     └─ 疑似真实 App Bug（断言失败 / 崩溃 / 界面错乱）
           └─▶ 不强行改资产掩盖！保留 Blocked 证据包定性为缺陷，
               按策略以 skip_current_case 续跑其余用例或上报人类评审
```

### 自愈防退化红线
- **严禁通过盲目放宽阈值（例如把模板阈值调低到 `0.3`）绕过阻断**；阈值下调必须有裁剪图对比依据。
- **严禁把真实产品 Bug 写成 Overlay 消掉**；只有确认属于正常打断（活动、权限、新手引导、弱网提示等）才可录入 `overlay.yaml`。
- **单次阻断自愈上限**：同一 `(case_id, state_id)` 连续自愈超过预设上限（建议 2~3 次）仍阻断时，停止自动修补并升级交由人类处理。
