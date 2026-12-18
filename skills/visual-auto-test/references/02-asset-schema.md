# 声明式 YAML 资产规范（Data over Code）

所有页面结构、主流程、弹窗拦截、归位策略、旁路观测与套件编排均以 YAML 资产声明，执行器代码不硬编码任何业务 UI 知识。运行前必须通过 `scripts/validate_assets.py` 静态校验。

## 1. 推荐工程目录结构

```text
<test-project>/
├── project.yaml          # 顶层工程清单（坐标系、资产索引、全局预算、插件槽位）
├── screens/              # Layer 2：Screen 与 Area 声明（每屏或每模块一个 YAML）
├── templates/            # Layer 2：模板截图、掩码等二进制视觉资产
├── routes/               # Layer 5：正常业务路径状态机
├── overlays/             # Layer 5：正交随机打断（弹窗/广告/权限/断网提示）
├── recovers/             # Layer 5：正交环境归位规则
├── profiles/             # Layer 5b：旁路观测配置（Phase 订阅、异常检测、基线）
└── suites/               # Layer 6：批量测试套件与阻断/续跑策略
```

---

## 2. 标识符与引用约定

- **标识符格式**：全部 ID 采用 `snake_case`（正则 `^[a-z][a-z0-9_]*$`），同一命名空间内全局唯一。
- **跨文件引用语法**：
  - Screen 引用：`screen: <screen_id>`
  - Area 引用：`area: <screen_id>.<area_id>`（或在同一 `screen` 上下文内简写后由校验器解析；**跨文件建议一律写全限定 `<screen_id>.<area_id>`**）
  - 模板图片引用：`template: templates/<relative_path>.png`（相对于 `project.yaml` 所在目录）
  - Route / Overlay / Recover / Profile 引用：均引用对应资产文件声明的顶层 `id`。

---

## 3. 七类 YAML 资产契约

### 3.1 `project.yaml`（工程总清单）
- `schema_version`: 整数，当前为 `1`。
- `project_id`: 工程唯一标识。
- `logical_viewport`: `{ width, height, coord_mode: "logical" | "normalized" }`，定义所有 `Area` 坐标的逻辑基准。
- `assets`: 声明各类资产路径列表或目录（`screens`、`routes`、`overlays`、`recovers`、`profiles`、`suites`）。
- `defaults`: 全局默认收敛预算（`poll_interval_ms`、`stable_frames`、`action_timeout_ms`、`overlay_max_consecutive`）。
- `adapters`: 占位配置（`device`、`launcher`、`probes`），骨架阶段仅声明类型名与参数槽位，不绑定代码。

### 3.2 `screen.yaml`（页面与区域建模）
每个文件可声明一个或多个 `screens` 条目：
- `id`: 页面唯一 ID（如 `home_lobby`）。
- `tier`: 热冷路径标签（`hot` / `cold`，默认 `hot`）。
- `match`: 页面指纹判定条件：
  - `all_of`: 必须全部命中的特征列表（`area` + `matcher`）
  - `any_of`: 至少命中其一的特征列表（可选）
  - `none_of`: 必须均未命中的排除特征列表（用于区分相似界面/遮罩态）
- `areas`: 命名区域字典，每个区域定义：
  - `rect`: `[x, y, w, h]`（基于 `logical_viewport`）
  - `anchor`: 可选屏幕锚点（`top_left` / `top_right` / `bottom_left` / `bottom_right` / `center`，用于异形屏/多比例自适应）
  - `matcher`: 默认识别器声明：
    - `type`: `template` | `ocr` | `color_hist` | `semantic`
    - `path`: `template` 类型时的模板图路径
    - `threshold`: 匹配阈值 `[0.0, 1.0]`
    - `text` / `pattern`: `ocr` 类型时的目标文本或正则
    - `prompt`: `semantic` 类型时的冷路径判定描述
    - `tier`: 可覆盖页面默认 `hot` / `cold`

### 3.3 `route.yaml`（正常业务状态机）
- `id`: 路由 ID。
- `entry_screen`: 入口前置要求页面（引用的 `screen_id` 必须存在）。
- `entry`: 起始状态名（必须在 `states` 中存在）。
- `recover_profile`: 可选，指定本路由默认使用的归位规则 ID。
- `states`: 状态字典，每个状态包含：
  - `expect_screen`: 进入本状态时预期所处页面（`screen_id`）。
  - `action`: 纯视觉输入动作（`tap`、`long_press`、`swipe`、`input_text`、`key`、`noop`），目标必须引用合法 `area`（或明确逻辑坐标）。**严禁出现 `sleep` / `delay` / `wait_fixed`**。
  - `converge`: 视觉闭环收敛条件（必须显式声明至少一项：`until_screen`、`until_area_present`、`until_area_absent`、`until_visual_delta` + `stable_frames` + `timeout_ms`）。
  - `checks`: 可选，本状态收敛后执行的 Layer 4 断言列表（`source: visual` 或 `source: probe` 且 `read_only: true`）。
  - `on_success`: 下一状态名或终态 `END`。
  - `on_fail`: 可选失败转移状态名；缺省时直接交由流控层按预算重试或触发 `Blocked`。

### 3.4 `overlay.yaml`（正交随机打断拦截）
- `id`: 拦截规则 ID。
- `priority`: 整数优先级（数值越大越先检测，如崩溃/断网 > 系统权限 > 活动广告）。
- `tier`: `hot`（高频热路径扫描）或 `cold`（主流程卡住时才触发）。
- `detect`: 识别条件（引用 `screen` 或直接声明 `all_of`/`any_of` 区域匹配）。
- `dismiss`: 消除动作列表（纯视觉输入 + 收敛条件 `until_absent` / `until_visual_delta`）。
- `max_retries`: 连续触发上限，超过判定为弹窗死循环并抛出 `Blocked`。
- **正交硬约束**：Overlay **禁止**引用任何 `route` ID 或 route 内部状态名。

### 3.5 `recover.yaml`（正交环境归位）
- `id`: 归位规则 ID。
- `target_screen`: 归位目标锚点页面（`screen_id`）。
- `max_steps`: 最大归位跳数预算。
- `rules`: 有序归位动作表，每条规则声明：
  - `when_screen`: 命中某已知 `screen_id`（或通配 `any_unknown`）
  - `action`: 返回/关闭/点击主页等视觉动作
  - `converge`: 收敛条件（至少要求画面变化或命中下一已知屏）
- `fallback_escalation`: 超过 `max_steps` 后的升级策略（`soft_restart_app` / `hard_restart_app` / `block`）。

### 3.6 `profile.yaml`（5b 旁路观测配置）
- `id`: 观测配置 ID。
- `read_only`: 必须为 `true`（静态校验强制门禁）。
- `subscribe_phases`: 监听的生命周期事件列表（如 `state_enter`, `state_converged`, `case_end`）。
- `frame_stream`: 独立取帧采样配置（`enabled`, `sample_fps`, `ring_buffer_frames`）。
- `detectors`: 异常检测器清单（如 `black_screen`, `frozen_frame`, `visual_regression`, `perf_budget`），每个检测器仅产出指标与告警事件，不得包含任何 UI 输入动作。
- `baselines`: 可选视觉或性能基线阈值窗口引用。

### 3.7 `suite.yaml`（第 6 层批量套件编排）
- `id`: 套件 ID。
- `default_recover`: 默认归位前置规则 ID。
- `profiles`: 本套件挂载的旁路 `profile` ID 列表。
- `overlays`: 本套件启用的 `overlay` ID 列表（支持 `all` 或显式白名单）。
- `on_blocked`: 默认阻断处理策略（`pause` / `skip` / `abort`）。
- `cases`: 有序用例列表，每个用例包含：
  - `id`: 用例 ID
  - `route`: 引用的 `route` ID
  - `pre_recover`: 布尔值，是否在执行前强制归位至 `route.entry_screen`（默认 `true`）
  - `on_blocked`: 可覆盖套件默认策略
  - `checks`: 用例级终态双源验收断言（可选）

---

## 4. 静态校验规则清单（`validate_assets.py`）

离线校验在执行前拦截以下问题：
1. **结构完整性**：缺少必需字段、`schema_version` 不匹配、ID 重复或非法命名。
2. **引用闭合性**：
   - `route.entry_screen`、`state.expect_screen`、`converge.until_screen`、`recover.target_screen`、`recover.rules[].when_screen` 引用的 `screen_id` 必须存在；
   - 所有 `area` 引用 `<screen_id>.<area_id>` 必须存在对应 Screen 与 Area；
   - `suite` 引用的 `route` / `overlay` / `recover` / `profile` ID 必须全部存在；
   - `template` 路径在 `--strict` 模式下必须真实存在于磁盘。
3. **状态图合法性**：`route.entry` 存在、`on_success` / `on_fail` 目标均为已定义状态或 `END`，检测孤立不可达状态并告警。
4. **反盲等纪律**：任何动作或步骤出现 `sleep` / `delay` / `wait_fixed` 直接报错；任何非 `noop` 动作缺少 `converge` 条件直接报错。
5. **正交性与只读纪律**：
   - `overlay` 中禁止出现 `route` / `next_state` 等业务路由字段；
   - `profile` 必须显式 `read_only: true` 且不得包含 `action` / `dismiss` / `input` 字段；
   - `checks` 中 `source: probe` 必须显式标注 `read_only: true`。
