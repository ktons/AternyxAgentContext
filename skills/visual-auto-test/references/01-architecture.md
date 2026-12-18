# 六层通用架构与层间契约

本框架通过严格的单向分层与旁路解耦，确保**上层资产与流控代码零平台绑定、零 App 内部 UI 树依赖**。

## 1. 架构拓扑与依赖方向

```text
  [6. Suite Orchestrator & Resume / Agent Loop]
        │  调度用例 / 归位前置 / 读写 Checkpoint / 处理 Blocked 策略
        ▼
  [5. Flow Core] ──────────只读 Phase 事件──────────▶ [5b. Observer / Profile]
   Route · Overlay · Recover · Blocked                    独立取帧流 · 异常检测 · 基线
        │                                                         │
        ├────────▶ [4. Checks / Assertions] ◀──可选只读探针───────┤
        │            视觉断言 + 内部态交叉验证                     │
        ▼                                                         ▼
  [3. OperationContext] ◀─────────────────────────────────────────┘
   帧生命周期 · 识别缓存 · 时钟/等待注入 · Trace 录屏
        │
        ▼
  [2. Vision & Screen Model]
   Screen / Area 声明 · 模板 / OCR / 语义识别 · 热冷路径分离
        │
        ▼
  [1. Device & Launcher Abstraction]
   最小输入/取帧协议 · 逻辑坐标系与多屏锚定 · App 生命周期管理
```

### 强约束（架构不变量）

1. **禁止跨层反向依赖**：下层不得 import 或感知上层概念（例如 Layer 1 不知道什么是 `Screen` 或 `Route`，Layer 2 不知道什么是 `Overlay` 或 `Suite`）。
2. **Layer 5b 严格旁路**：`Observer / Profile` 仅订阅 Layer 5 发出的只读 `PhaseEvent` 并消费独立只读帧流，**无权发送输入、无权修改 Route 状态指针、不得阻塞主闭环取帧**。
3. **Layer 1 极小化**：所有平台差异（ADB、Win32、macOS CGEvent、CDP、引擎 IPC 等）严格收敛在 Layer 1，保证替换平台只需实现一组最小协议。
4. **资产与执行器分离**：Layer 2/4/5/5b/6 的业务知识全部由 YAML 资产提供，代码层只实现通用解释器与状态机。

---

## 2. 逐层职责清单

### Layer 1：设备与环境适配层（Device & Launcher Abstraction）
- **最小输入协议**：点击、长按、拖拽/滑动、文本输入、按键/组合键（全部接收逻辑坐标）。
- **最小取帧协议**：按需抓取最新整帧（含单调递增 `frame_id`、单调时间戳 `monotonic_ms`、物理分辨率与像素格式），支持为 Layer 5b 提供独立只读帧订阅或节流拷贝。
- **逻辑坐标系与多屏锚定**：统一将 YAML 中声明的逻辑坐标（归一化 `[0..1]` 或基准分辨率如 `1920x1080`）映射到目标窗口/主屏/副屏物理像素，并处理 DPI 缩放、黑边（letterbox）与多屏偏移。
- **App 生命周期管理**：启动、附着、前置聚焦、软/硬重启、进程存活探测与崩溃转储捕获。
- 详细抽象契约见 [05-adapter-contracts.md](05-adapter-contracts.md)。

### Layer 2：感知与界面建模层（Vision & Screen Model）
- **Screen / Area 建模**：基于 YAML 声明的 `Screen`（页面指纹：必需/排除特征组合）与 `Area`（ROI 矩形区域，支持锚点与相对边距）。
- **多后端识别器**：
  - 模板匹配（Template / 多尺度 / 掩码 / 颜色直方图）
  - OCR（指定 Area 文本识别与正则/包含判定）
  - 语义识别（可选 VLM / 视觉分类器，用于高度动态或非固定像素界面）
- **热冷路径分离**：
  - **热路径（高频低延迟）**：ROI 裁剪 + 轻量特征/模板匹配 + 帧差检测，用于常规状态推进、稳态判断与高频弹窗监测；
  - **冷路径（低频高开销）**：全屏扫描、OCR、多尺度/语义 VLM 识别，仅在热路径未命中、进入兜底识别或 Blocked 诊断时按预算触发。

### Layer 3：运行期上下文（OperationContext）
- **帧生命周期管理**：每轮感知周期冻结单张 `FrameSnapshot`，确保同一轮内多个 `Screen`/`Area`/`Overlay` 判定基于**同一帧**，消除竞态撕裂。
- **同帧识别缓存**：按 `(frame_id, area_id, matcher_signature)` 缓存匹配分数与 OCR 结果，避免重复计算。
- **时钟与等待注入**：统一抽象 `Clock`（生产使用单调时钟，单测/回放可注入虚拟时钟），驱动收敛超时预算与节流周期，禁止散落 `time.sleep`。
- **Trace 录屏与环形缓冲**：维护最近 `N` 帧关键帧与动作/判定环形缓冲（Ring Buffer），正常通过时低成本丢弃或按策略归档，触发 `Blocked` 时一键冻结落盘。

### Layer 4：验收层（Checks / Assertions）
- **视觉断言（主源）**：基于 Layer 2/3 对屏幕元素出现/消失、区域文本、数值区间、画面稳态或与参考基线的相似度做判定。
- **内部态只读旁路断言（可选辅源）**：通过只读 `ReadOnlyProbe`（如日志流、内存/状态端点、HTTP 调试接口、引擎诊断通道）交叉验证不可见内部态（例如确认 UI 显示“保存成功”的同时本地文件/状态机确实已落盘）。
- 断言输出统一的 `CheckResult`（`pass / fail / inconclusive` + 视觉证据 + 可选探针快照）。

### Layer 5：声明式流控引擎（Flow Core）
- **Route 状态机**：按 YAML 定义的状态节点、动作、收敛守卫（Convergence Guard）与分支迁移推进业务主路径。
- **Overlay 拦截器**：与 Route 完全正交；在每次取帧决策前或动作未收敛时扫描激活中的全局/分组弹窗规则，命中后优先处理并交还控制权给原 Route 节点。
- **Recover 归位器**：与 Route/Overlay 正交；在用例开始前（归位前置）或连续失配/迷路时，基于“当前识别到的任意已知 Screen”沿归位图逐跳返回指定 `anchor_screen`（如主页/大厅），超步数则升级为重启 App 或触发 `Blocked`。
- **Blocked 契约发射器**：当动作超预算未收敛、Overlay 死循环、Recover 失败或断言硬失败时，构造标准化的 Blocked 证据包并向上抛出结构化阻断信号。

### Layer 5b：旁路观测层（Observer / Profile）
- **Phase 事件总线**：订阅 Layer 5/6 发布的生命周期事件（`suite_start`、`case_start`、`state_enter`、`action_dispatched`、`state_converged`、`overlay_handled`、`blocked`、`case_end` 等），用于将观测指标精确切分到业务阶段。
- **独立取帧流**：以独立采样频率拉取只读帧，不抢占主流程热路径。
- **异常检测与基线**：挂接黑屏/花屏/冻帧检测、帧率/卡顿/内存/CPU 采集、视觉基线回归（可对接 `frame-verification` 或图形指标工具）。

### Layer 6：编排与协同层（Suite Orchestrator & Resume / Agent Loop）
- **批量调度**：按 `suite.yaml` 顺序或分组执行多个用例，管理全局预算与环境隔离。
- **归位前置**：每个用例执行前强制校验目标 `entry_screen`，不在锚点则先调 Layer 5 `Recover` 归位，避免前序用例污染后续用例。
- **阻断策略分发**：按套件或用例策略响应 `Blocked`：`pause`（挂起等待人/Agent 修复后原地续跑）、`skip`（落盘证据包，尝试 Recover 后跳过继续跑下一用例）、`abort`（立即中止套件）。
- **断点续跑（Resume）**：持久化 `checkpoint.json`（已完成用例、当前用例/状态/尝试计数、资产版本摘要），修复资产后可从精确断点恢复。
- **统一报告**：聚合用例结果、Blocked 与自愈历史、Profile 阶段基线报告与证据索引。

---

## 3. 骨架演进路线（后续迭代参考）

当前阶段仅交付本 skill 的**契约骨架、声明模板与离线校验器**。后续进入具体工程落地时建议分阶段实现：

1. **M1 契约与资产校验（已完成骨架）**：固化 YAML Schema、Blocked Schema 与 `validate_assets.py`。
2. **M2 核心执行器内核（平台无关）**：实现 Layer 2~6 纯内核 + 内存 Mock Device（用离线录制帧序列回放验证状态机、Overlay 抢占、Recover 归位与 Checkpoint 续跑）。
3. **M3 首个目标平台适配**：按 `05-adapter-contracts.md` 实现具体平台 Layer 1 Adapter 与首个被测 App 的 YAML 资产。
4. **M4 旁路 Profile 与 Agent 自愈闭环**：挂载真实性能/视觉异常检测器，并接入 Agent 自动消费 Blocked 证据包 → 补资产 → `validate_assets.py` → `resume`。
