---
name: roadmap-planning
description: 规划复杂长任务的里程碑路线图、拆解当前里程碑任务切片与目标导向验收方案时使用；产出唯一的 roadmap.md 与当前里程碑切片 milestone-M1.md，按滚动波在里程碑节点动态展开后续计划。
---

# 里程碑路线图规划

将复杂目标拆解为**多里程碑（Milestone）+ 里程碑内多轮迭代**的执行路线图，以单一事实源承载规划与验收，既控制上下文与 Token 消耗，又为自主长任务提供清晰的阶段验收节点。

## 规划原则

- **主 Agent 轻勘察**：规划期需要摸底仓库时，派发独立的只读**勘察子 Agent（Explorer）**优先阅读 `.agents/docs/overview-architecture.md`（模块快速索引）与相关模块文档，返回压缩后的事实简报（符号锚点 `path::symbol`、接口边界、关键风险），主 Agent 基于简报做规划，保持主上下文精简。
- **单一事实源**：只产出 `.agents/docs/temp/roadmap.md`（全局目标、里程碑总览、当前活跃里程碑任务表）与当前活跃里程碑切片 `.agents/docs/temp/milestone-M1.md`。关键方案取舍直接精简记录在里程碑切片中，无需另写重复的开发文档副本。
- **滚动波展开（Rolling-Wave）**：仅将当前活跃里程碑（M1）展开到任务切片与符号锚点；后续里程碑（M2, M3...）在 `roadmap.md` 中先明确目标、交付物与验收方向，待上一里程碑收口进入 **Replan Gate** 时，再依据真实落地代码动态生成 `milestone-M<N>.md`。
- **目标导向验收前置**：在拆解执行任务的同时，先写清每个里程碑“做完后真实产出是什么样”，结合不变量、能力矩阵、锚定 Rubric 或人工校准点确定验收方案（详见 `goal-verification`）。
- **探索任务显式化**：对存在未知设计或前沿创新方向的阶段，优先设置 `Spike` 类型任务，以验证原型与收敛方案作为交付物，随后通过 Replan Gate 进入正式 `Build` 阶段。

## 规划步骤

1. **对齐目标与边界**：明确最终要达成的能力、范围边界与可选专项 skill；存在关键方向分歧时先向用户确认，给出主流推荐方案与权衡。
2. **委托只读勘察**：派发 Explorer 子 Agent 按“模块快速索引 → 已有资料 → 必要源码/资产”收集 `HEAD`、关键锚点、现有先例与运行/验收入口，输出结构化简报。
3. **划分里程碑（M1, M2, ...）**：按可独立交付、可端到端验收的阶段能力划分里程碑，为每个里程碑写明核心交付物与目标导向验收方向。
4. **展开当前里程碑切片（`milestone-M1.md`）**：
   - 简明写定本里程碑已拍板的方案形状与接口契约；
   - 将里程碑拆分为可独立验证、适合高频本地 commit 的原子迭代任务（`T1.1`, `T1.2`...），标注任务类型（`Build` / `Spike`）与依赖；
   - 按 `goal-verification` 写明本里程碑的 **Milestone Gate 全量验收方案** 与通往 M2 的 **Replan Gate 检查项**。
5. **写入控制面（`roadmap.md`）**：填入总目标、里程碑总览与 M1 任务表，确认子 Agent 仅读对应任务切片即可独立开工后交付用户确认；收到执行指令后转入 `autonomous-dispatch`。

## 模板与协同

- 控制面模板：[roadmap 模板](templates/roadmap-template.md)
- 当前里程碑切片模板：[里程碑切片模板](templates/milestone-slice.md)
- 入库/临时文档落位与收口清理遵循 `AGENTS.md`；长流程调度与 Replan Gate 见 `autonomous-dispatch`；目标导向验收见 `goal-verification`。
