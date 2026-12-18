# 适配层与只读探针抽象契约（待工程落地实现）

本文件定义骨架中**有意留白**的可插拔边界：Layer 1（设备与环境适配）、Layer 4（只读内部态探针）与 Layer 5b（旁路观测插件）。后续接入具体 App 与平台时，只需按以下契约实现适配器，无需改动流控引擎与声明式资产模型。

---

## 1. Layer 1：设备适配契约（`DeviceAdapter`）

只暴露最小输入与取帧能力，屏蔽操作系统、投屏协议与输入驱动细节：

```text
interface DeviceAdapter:
  # 能力查询与视口信息
  get_viewport_info() -> ViewportInfo
    # 返回物理分辨率 (phys_w, phys_h)、DPI 缩放、目标窗口在多屏中的偏移、有效内容区 (content_rect)

  # 取帧（主闭环同步拉取）
  capture_frame() -> RawFrame
    # 返回 { frame_id: int, monotonic_ms: int, width: int, height: int, format: "RGB8"|"RGBA8"|"BGRA8", bytes: buffer }

  # 独立只读帧订阅（供 Layer 5b 旁路观测使用；不得阻塞 capture_frame）
  subscribe_frames(sample_fps: float) -> FrameStream

  # 最小逻辑坐标输入原语（坐标均先经 CoordinateMapper 转物理像素）
  tap(x: float, y: float) -> void
  long_press(x: float, y: float, duration_ms: int) -> void
  swipe(x1: float, y1: float, x2: float, y2: float, duration_ms: int) -> void
  input_text(text: str, clear_first: bool = false) -> void
  press_key(key_code: str, modifiers: list[str] = []) -> void
```

### 坐标映射契约（`CoordinateMapper`）
- 支持两种声明模式（由 `project.yaml` 的 `logical_viewport.coord_mode` 决定）：
  - `logical`：按基准逻辑分辨率（如 `1920x1080`）等比缩放，并叠加目标窗口黑边/内容区偏移与 `anchor` 边缘吸附；
  - `normalized`：`[0.0, 1.0]` 归一化坐标直映有效内容区。
- 必须提供反向映射 `phys_to_logical(px, py)`，用于在 `annotated_frame.png` 与 `Blocked` 证据包中输出统一坐标系诊断信息。

---

## 2. Layer 1：应用生命周期契约（`LauncherAdapter`）

将“怎么启动/聚焦/重启/判断存活”从流控逻辑中剥离：

```text
interface LauncherAdapter:
  launch(args: dict) -> ProcessHandle
  attach(selector: dict) -> ProcessHandle
  bring_to_front() -> void
  is_alive() -> bool
  soft_restart() -> void     # 尽量保留本地状态/登录态
  hard_restart() -> void     # 彻底冷启（由 recover.fallback_escalation 调用）
  collect_crash_artifacts(out_dir: str) -> list[str]  # 可选：崩溃转储/日志采集
```

### 常见目标平台落地示例（供后续迭代规划参考，当前不实现）
- **Windows / macOS 桌面应用或游戏**：窗口捕获（DXGI / ScreenCaptureKit / 引擎离屏帧）+ 系统输入注入（SendInput / CGEvent）+ 进程管理。
- **Android / iOS 移动设备**：ADB / scrcpy / WDA 取帧与触控输入 + `am start` / `idevice` 生命周期管理。
- **Web / Electron**：Playwright / CDP 仅消费截图与鼠标键盘原语（保持黑盒纯视觉驱动，按需用 CDP 只读接口做 Layer 4 探针）。
- **离线回放 / 单元测试（推荐 M2 优先实现）**：`MockReplayDevice`，从录制目录回放帧序列并校验输入事件，用于无真机验证状态机与 Blocked/Resume 逻辑。

---

## 3. Layer 4：只读内部态探针契约（`ReadOnlyProbe`）

遵守原则 4（**驱动黑盒化、断言双源化**）：探针仅供 Layer 4 验收交叉验证与 `Blocked` 证据采集，**严禁提供任何写操作或 UI 驱动方法**。

```text
interface ReadOnlyProbe:
  id: str
  is_read_only: true  # 固定为 true

  # 执行单次只读查询（例如查询日志关键字、内部状态变量、接口状态码、文件落盘校验）
  query(spec: dict) -> ProbeObservation
    # 返回 { ok: bool, value: any, observed_at_ms: int, raw_excerpt: str }

  # 阻断现场快照（写入 blocked/<id>/probe_snapshot.json）
  dump_snapshot() -> dict
```

---

## 4. Layer 5b：旁路观测插件契约（`ObserverPlugin`）

遵守原则 2（**关注点彻底正交**）：插件通过事件总线和独立帧流挂接，按 `profile.yaml` 配置启用。

```text
interface ObserverPlugin:
  id: str

  on_phase_event(event: PhaseEvent) -> void
    # event: { phase, timestamp_ms, suite_id, case_id, route_id, state_id, meta }

  on_frame(frame: RawFrame, current_phase: PhaseEvent | null) -> void
    # 独立采样帧回调（如黑屏检测、冻帧检测、帧率/视觉指标计算）

  flush_report(out_dir: str) -> ObserverSummary
    # 输出本轮阶段化指标摘要、基线对比结果与异常告警列表（severity: info | warn | fatal）
```

### 与仓库现有专项 Skill 的协同接口
- **逐字节/差异掩膜视觉基线**：Layer 5b 落盘的关键阶段裸帧/PNG 可直接交由 `frame-verification` 执行逐字节对比与作用域掩膜量化。
- **长流程里程碑验收**：套件产出的最终报告、通过率矩阵与 Profile 观测摘要，可直接作为 `goal-verification` 第 1/2 层的端到端输入证据。
