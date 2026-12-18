---
name: visual-auto-test
description: 不限 App 与平台的视觉闭环自动测试框架骨架：基于声明式 YAML 状态机、热冷路径视觉感知、正交旁路观测与人机协同（Agent-in-the-loop）阻断续跑闭环，实现跨端长流程自动化测试、抗随机弹窗、自动归位与证据化排障；搭建或迭代跨平台视觉自动测试工程时使用。
---

# 跨平台视觉闭环自动测试（Visual Auto Test）

职责：提供一套**不依赖被测 App 暴露内部 UI 树**、不绑定具体平台与技术栈（桌面/移动端/游戏/Web/嵌入式）的自动测试骨架，以「**视觉闭环驱动的声明式状态机 + 可插拔观测旁路 + 人机协同（Agent-in-the-loop）恢复闭环**」稳定执行长流程、自动抗弹窗、可归位、可断点续跑。

> **当前阶段边界（骨架版）**：本 skill 先确立六层架构契约、声明式 YAML 资产规范、Blocked/Resume 协同协议与离线静态校验器；**不包含**具体平台（ADB/Win32/WebDriver/引擎 SDK 等）的 Layer 1 适配代码，后续接入真实工程时按 [适配层契约](references/05-adapter-contracts.md) 增量挂载。

## 六层通用骨架

```text
┌────────────────────────────────────────────────────────────────────┐
│ 6. 编排与协同层 (Suite Orchestrator & Resume / Agent Loop)          │
│    批量调度 · 归位前置 · 阻断暂停/跳过 · 断点续跑 · 报告             │
├──────────────────────────────┬─────────────────────────────────────┤
│ 5. 声明式流控引擎 (Flow Core) │ 5b. 旁路观测层 (Observer / Profile) │
│    Route 状态机 · Overlay 拦截│     Phase 事件总线 · 独立取帧流      │
│    Recover 归位 · Blocked 契约│     异常检测 · 视觉/性能基线         │
├──────────────────────────────┴─────────────────────────────────────┤
│ 4. 验收层 (Checks / Assertions)                                     │
│    视觉断言 + 可选应用内部态旁路交叉验证                             │
├────────────────────────────────────────────────────────────────────┤
│ 3. 运行期上下文 (OperationContext)                                  │
│    帧生命周期 · 识别缓存 · 时钟/等待注入 · Trace 录屏               │
├────────────────────────────────────────────────────────────────────┤
│ 2. 感知与界面建模层 (Vision & Screen Model)                         │
│    Screen / Area 声明 · 模板 / OCR / 语义识别 · 热冷路径分离         │
├────────────────────────────────────────────────────────────────────┤
│ 1. 设备与环境适配层 (Device & Launcher Abstraction)                 │
│    最小输入/取帧协议 · 逻辑坐标系与多屏锚定 · App 生命周期管理       │
└────────────────────────────────────────────────────────────────────┘
```

各层职责、依赖方向（严格上层依赖下层抽象，5b 通过只读事件/独立帧流旁路解耦）与接口边界见 [架构与层间契约](references/01-architecture.md)。

## 五大核心设计原则

1. **资产即流程，代码只做执行器（Data over Code）**：页面长什么样（Screen/Area）、弹窗怎么关（Overlay）、正常路径怎么走（Route）、异常怎么归位（Recover）、旁路看什么（Profile）、套件怎么排（Suite）全部声明在 YAML；运行前必须先过离线静态校验，阻断悬空引用与非法声明。
2. **关注点彻底正交**：`Route`（主流程）、`Overlay`（随机打断）、`Recover`（环境归位）、`Profile`（旁路观测）四维解耦；扩展任意一维不得修改另外三者的定义与代码。
3. **基于画面反馈闭环，禁止盲等**：所有动作推进以「画面变化（visual delta）+ 目标态收敛（screen/area match + 连续稳态帧）」为条件，**严禁在资产与执行器中引入无条件 `sleep` / `delay`**。
4. **驱动黑盒化、断言双源化**：操作链路默认纯视觉输入（保证跨 App/跨引擎复用）；验收（Layer 4）与旁路排障（Layer 5b）允许按需挂载应用内部**只读探针**做交叉验证，探针不得反向驱动 UI。
5. **把“失败”做成面向人/Agent 的标准协议**：任何无法自动收敛或超预算的情况必须吐出结构化 **Blocked 证据包**（截图、ROI 裁剪、识别明细、最近 Trace、Checkpoint 断点）并按策略 `pause` / `skip` / `abort`，支持人或 AI Agent 看图补资产后原地 `resume`。

## 标准工作流

1. **落地工程资产骨架**：在目标测试工程复制 `templates/` 下的清单与 YAML 模板（`project.yaml`、`screens/`、`routes/`、`overlays/`、`recovers/`、`profiles/`、`suites/`），按 [YAML 资产规范](references/02-asset-schema.md) 声明逻辑坐标系与页面/流程资产。
2. **离线静态校验（运行前硬门禁）**：运行 `validate_assets.py` 检查所有 `screen` / `area` / `template` / `route` / `overlay` / `recover` / `profile` 引用完整性、状态图连通性、禁用 `sleep` 规则与正交约束；未通过禁止起跑。
3. **挂载适配层与运行**：按 [适配层契约](references/05-adapter-contracts.md) 接入目标平台的最小 Device/Launcher 实现及可选只读探针/观测 Profile；执行器由第 6 层按「归位前置 → Route 推进 + Overlay 实时抢占 + Profile 旁路采集 → 双源验收」驱动闭环。
4. **Agent-in-the-loop 阻断自愈闭环**：
   - 运行命中不可自动恢复状态时，流控层冻结现场、写入 `checkpoint.json` 并产出符合 [blocked-bundle.schema.json](templates/blocked-bundle.schema.json) 的证据包；
   - 人或 AI Agent 读取证据包（现场整帧、候选区域裁剪、最近 N 步 Trace、匹配分数与失败原因）；
   - 判定归因并仅修补声明式资产（补新 `Overlay` 拦截弹窗 / 补 `Screen` 变体或调整阈值 / 修正 `Route` 分支 / 补 `Recover` 路径），**不写临时补丁代码**；
   - 重跑离线校验通过后，携带 `checkpoint.json` 原地 `resume` 续跑并记录复现结论。
5. **报告与基线沉淀**：套件收口输出结构化报告（通过率、阻断与自愈记录、Profile 异常与视觉/性能指标）；涉及逐字节帧验收或目标导向评估时，可组合 [frame-verification](../frame-verification/SKILL.md) 与 [goal-verification](../goal-verification/SKILL.md)。

## 离线校验入口

```bash
# 校验整个声明式测试资产工程（严格模式，要求模板图文件真实存在）
python3 <skill>/scripts/validate_assets.py <project.yaml> --strict

# 骨架联调模式（允许模板图片尚未采集落盘，仅校验 YAML 结构、交叉引用与设计纪律）
python3 <skill>/scripts/validate_assets.py <project.yaml> --allow-missing-templates

# 运行校验器内置自测（验证正例/反例：悬空引用、非法 sleep、正交越界等）
python3 <skill>/scripts/validate_assets.py --self-test
```

脚本仅依赖 Python 3 标准库（若环境已装 PyYAML 则优先使用，否则自动回退内置严格 YAML 子集解析器）。

## 按需参考

| 主题 | 文档 |
|---|---|
| 六层架构职责、依赖方向、层间契约与扩展清单 | [架构与层间契约](references/01-architecture.md) |
| Screen / Area / Route / Overlay / Recover / Profile / Suite YAML 规范 | [声明式资产规范](references/02-asset-schema.md) |
| 视觉闭环流控、热冷路径分离、收敛判定与四维正交调度 | [流控与视觉收敛](references/03-flow-and-convergence.md) |
| Blocked 证据包协议、Checkpoint 断点结构与 Agent 自愈闭环 | [阻断协议与续跑闭环](references/04-blocked-and-resume.md) |
| Device / Launcher / ReadOnlyProbe / Observer 抽象接口契约（待适配） | [适配层与探针契约](references/05-adapter-contracts.md) |

## 模板清单

| 模板 | 用途 |
|---|---|
| [templates/project.yaml](templates/project.yaml) | 顶层工程配置（逻辑坐标系、资产路径、收敛预算与插件槽位） |
| [templates/screen.yaml](templates/screen.yaml) | Screen / Area / 模板 / OCR / 语义特征声明示例 |
| [templates/route.yaml](templates/route.yaml) | 视觉收敛驱动的声明式 Route 状态机与双源断言示例 |
| [templates/overlay.yaml](templates/overlay.yaml) | 正交随机打断 Overlay 拦截声明示例 |
| [templates/recover.yaml](templates/recover.yaml) | 正交环境归位 Recover 声明示例 |
| [templates/profile.yaml](templates/profile.yaml) | 5b 旁路观测 Profile（Phase 监听、独立取帧、视觉/性能基线）示例 |
| [templates/suite.yaml](templates/suite.yaml) | 第 6 层批量套件编排、归位前置与阻断策略示例 |
| [templates/blocked-bundle.schema.json](templates/blocked-bundle.schema.json) | Blocked 证据包与 Checkpoint 标准 JSON Schema |

## 纪律与演进边界

- **禁止在执行器硬编码页面坐标或弹窗特判**：一切页面差异与弹窗处理回写 YAML 资产并通过静态校验。
- **禁止以 `sleep` 替代状态收敛**：需要等待动画/加载结束时，必须显式声明视觉稳态（`stable_frames`）或目标/离开条件（`until_screen` / `until_absent` / `until_visual_delta`）。
- **旁路严格只读**：Layer 4 探针与 Layer 5b Observer 只能观测、打标与上报，禁止向设备发送输入事件或篡改 Route 状态。
- **迭代演进路径**：本骨架确立后，后续迭代按「补齐 Layer 1 具体平台 Adapter → 实现 Layer 2~3 感知与上下文内核 → 实现 Layer 5~6 流控/编排执行器 → 接入真实项目资产与 Agent 自愈 runner」分里程碑推进。
