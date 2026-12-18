# 视觉闭环流控与状态收敛机制

本文件定义 Layer 2、Layer 3 与 Layer 5 如何协作，实现「**无 UI 树依赖、消灭盲等 sleep、四维正交抗打断**」的稳定执行循环。

## 1. 感知热冷路径分离（Layer 2）

视觉识别既有毫秒级操作，也有百毫秒/秒级重操作。为兼顾长流程吞吐与复杂界面泛化，强制区分两条路径：

| 维度 | 热路径（Hot Path） | 冷路径（Cold Path） |
|---|---|---|
| 典型手段 | ROI 模板匹配、颜色直方图、局部边缘/哈希、帧差（Frame Delta） | 全屏多尺度搜索、OCR 文本识别、VLM 语义判定 |
| 触发时机 | 每一轮状态感知、高频 Overlay 探测、动作后的视觉变化与稳态判定 | 热路径连续未命中、显式声明 `tier: cold` 的 Screen/Overlay、进入 Recover/Blocked 前的深度辨识 |
| 性能目标 | 低延迟、可高频轮询（如 5~15 Hz） | 按预算限频触发（避免拖慢主闭环） |
| 缓存策略 | 绑定 `(frame_id, area_id, matcher_sig)` 同帧复用 | 除同帧缓存外，可对稳定帧（帧差 < 阈值）跨帧复用直至画面变化 |

---

## 2. 帧生命周期与运行期上下文（Layer 3）

每一轮决策脉冲（Tick）遵循严格的帧生命周期：

1. **Acquire（取帧冻结）**：从 Layer 1 拉取最新帧并封装为不可变 `FrameSnapshot(frame_id, monotonic_ms, image, viewport)`。
2. **Scope Cache（同帧缓存）**：本 Tick 内所有 Screen 识别、Overlay 检测、Check 视觉断言共享同一 `FrameSnapshot` 与识别缓存，杜绝同一轮中“前半句看到页面 A，后半句看到页面 B”的竞态。
3. **Trace Ring Buffer（环形留痕）**：将关键帧（或缩略帧）及本 Tick 的识别得分、触发动作写入内存环形缓冲区；仅当发生状态切换、断言完成或 `Blocked` 时按策略落盘。
4. **Release（释放）**：Tick 结束后显式释放大图引用，控制长流程内存常驻上界。

---

## 3. 消灭盲等：视觉变化 + 状态收敛（Convergence）

**核心原则**：任何输入动作发出后，**严禁执行固定 `sleep(N)`**，而是进入显式的两段式收敛闭环：

```text
[发动作前快照 F0]
       │
       ▼  Dispatch Action (Layer 1)
[阶段 A：动作生效确认 (Action Effect)]
   在 effect_timeout_ms 内轮询帧序列：
   - 观察目标区域或全屏 visual_delta >= min_delta（确认输入已被 App 响应）
   - 若超时仍无变化，按动作重试预算重试（防吞点/掉帧），而非盲等后误判
       │
       ▼
[阶段 B：目标态收敛 (State Convergence)]
   在 timeout_ms 内轮询帧序列，直到满足：
   1. 业务条件成立：until_screen / until_area_present / until_area_absent 命中；且
   2. 视觉稳态成立：连续 stable_frames 帧满足帧间变化 <= settle_delta_max
      （确保过渡动画、淡入淡出、列表惯性滚动真正停止）
       │
       ├── 满足 ──▶ 发布 state_converged 事件，流转 on_success
       └── 超时 ──▶ 触发 Overlay 检查 / 冷路径复核 / 重试，仍失败则转 Blocked
```

### 常见收敛组合模式
- **页面跳转**：`until_screen: <next_screen>` + `stable_frames: 2`。
- **关闭弹窗**：`until_area_absent: <overlay_area>` + `stable_frames: 2`。
- **同页状态切换（如 Tab/开关/输入框）**：`until_area_present: <active_indicator>` 或 `until_visual_delta: { area: <target>, min_delta: 0.05 }` + `stable_frames: 2`。
- **长耗时加载（Loading 遮罩）**：`until_area_absent: <loading_spinner>` + 较长 `timeout_ms` + 心跳保活（期间每轮仍受热路径 Overlay 与异常检测监控）。

---

## 4. 四维正交调度优先级（Layer 5 & 5b）

正常路径（`Route`）、随机打断（`Overlay`）、环境重置（`Recover`）、旁路观测（`Profile`）互不侵入。主控制循环在每个 Tick 内按固定优先级裁决：

1. **进程与环境健康检查（最高优先）**：检测 App 是否崩溃/退后台/黑屏死锁；异常直接按策略走 Recover 或立即 Blocked。
2. **Overlay 抢占拦截**：
   - 先扫描 `tier: hot` 的 Overlay（按 `priority` 降序）；
   - 若当前 Route 预期页面未命中或收敛超时，再补充扫描 `tier: cold` 的 Overlay；
   - 一旦命中某 Overlay：发布 `overlay_detected` → 执行其 `dismiss` 闭环 → 发布 `overlay_handled` → **回到原 Route 当前状态重新评估**（不推进 Route 状态指针）；
   - 连续拦截超过 `overlay_max_consecutive` 或同一 Overlay 超过 `max_retries`，判定为弹窗死循环 → 触发 `Blocked(reason=OVERLAY_LOOP)`。
3. **Route 状态推进**：
   - 确认当前帧匹配当前状态的 `expect_screen`；
   - 若匹配：执行动作 → 进入视觉收敛闭环 → 执行本状态 `checks` → 发布 `state_converged` → 迁移 `on_success`；
   - 若不匹配且已排除 Overlay：按容错策略触发冷路径辨识或切入 `Recover` / `Blocked(reason=UNEXPECTED_SCREEN)`。
4. **Recover 归位模式**（由 Suite 前置归位或失配恢复显式进入）：
   - 在每步识别当前实际所处 `Screen`；
   - 若已处于 `target_screen` 且视觉稳态成立，归位成功；
   - 否则按 `recover.yaml` 规则表执行单步归位动作并等待画面变化；
   - 超过 `max_steps` 后执行 `fallback_escalation`（软重启 / 硬重启 / 触发 `Blocked(reason=RECOVER_EXHAUSTED)`）。
5. **Profile 旁路观测（全程并行解耦）**：
   - 独立消费 `PhaseEvent` 与独立取帧流；
   - 记录阶段耗时、视觉异常或性能超标；仅当某检测器显式配置了 `severity: fatal` 时，向编排层发出只读告警信号供编排层在安全边界中止或标记失败。
