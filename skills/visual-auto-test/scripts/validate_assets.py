#!/usr/bin/env python3
"""跨平台视觉闭环自动测试 - 声明式 YAML 资产离线静态校验器。

定位：在任何运行/续跑之前，对 project.yaml 及其引用的 screen / route / overlay /
recover / profile / suite 资产做静态闭环检查，贯彻五大设计原则：
  1. Data over Code：静态检查所有 screen / area / template / route / overlay /
     recover / profile / probe 引用是否闭合，阻断悬空引用；
  2. 四维正交：禁止 Overlay 耦合 Route 状态，禁止 Profile 含 UI 输入动作；
  3. 禁止盲等：拦截 sleep / delay / wait_fixed，要求非 noop 动作显式声明 converge；
  4. 断言双源只读：探针断言必须显式标注 read_only: true；
  5. 面向人/Agent 友好输出：支持 --json 机读结果，便于自愈闭环自动门禁。

零第三方强制依赖：若环境已装 PyYAML 则优先使用 yaml.safe_load，否则自动回退内置
严格 YAML 子集解析器（支持块级映射/列表、行内 []/{}、引号字符串、数字、布尔、null、注释）。

用法：
  python3 validate_assets.py <project.yaml> [--strict] [--allow-missing-templates] [--json]
  python3 validate_assets.py --self-test
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

try:
    import yaml as _pyyaml  # type: ignore
except ImportError:
    _pyyaml = None

SCHEMA_VERSION = 1
ID_RE = re.compile(r"^[a-z][a-z0-9_]*$")
VALID_TIERS = {"hot", "cold"}
VALID_ANCHORS = {"top_left", "top_right", "bottom_left", "bottom_right", "center"}
VALID_MATCHER_TYPES = {"template", "ocr", "color_hist", "semantic"}
VALID_ACTION_TYPES = {"tap", "long_press", "swipe", "input_text", "key", "noop"}
FORBIDDEN_SLEEP_ACTIONS = {"sleep", "delay", "wait", "wait_fixed", "wait_ms", "pause_ms"}
CONVERGE_KEYS = {
    "until_screen",
    "until_area_present",
    "until_area_absent",
    "until_visual_delta",
    "min_visual_delta",
}
VALID_ESCALATIONS = {"soft_restart_app", "hard_restart_app", "block"}
VALID_BLOCKED_POLICIES = {"pause", "skip", "abort"}
VALID_PHASES = {
    "suite_start",
    "case_start",
    "pre_recover",
    "state_enter",
    "action_dispatched",
    "state_converged",
    "overlay_detected",
    "overlay_handled",
    "blocked",
    "case_end",
    "suite_end",
}
FORBIDDEN_OVERLAY_KEYS = {"route", "routes", "states", "next_state", "on_success", "on_fail"}
FORBIDDEN_PROFILE_KEYS = {"action", "actions", "dismiss", "input", "tap", "swipe", "key"}


# ======================================================================================
# 零依赖 YAML 子集解析器（当环境未安装 PyYAML 时自动启用）
# ======================================================================================

class YamlParseError(ValueError):
    pass


def _strip_comment(line: str) -> str:
    in_single = False
    in_double = False
    escaped = False
    for idx, ch in enumerate(line):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and in_double:
            escaped = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double:
            if idx == 0 or line[idx - 1].isspace():
                return line[:idx].rstrip()
    return line.rstrip()


def _split_inline_items(text: str) -> list[str]:
    items: list[str] = []
    buf: list[str] = []
    depth_sq = 0
    depth_cu = 0
    in_single = False
    in_double = False
    escaped = False
    for ch in text:
        if escaped:
            buf.append(ch)
            escaped = False
            continue
        if ch == "\\" and in_double:
            buf.append(ch)
            escaped = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif not in_single and not in_double:
            if ch == "[":
                depth_sq += 1
            elif ch == "]":
                depth_sq -= 1
            elif ch == "{":
                depth_cu += 1
            elif ch == "}":
                depth_cu -= 1
            elif ch == "," and depth_sq == 0 and depth_cu == 0:
                items.append("".join(buf).strip())
                buf = []
                continue
        buf.append(ch)
    tail = "".join(buf).strip()
    if tail:
        items.append(tail)
    return items


def _find_colon(text: str) -> int:
    in_single = False
    in_double = False
    escaped = False
    depth_sq = 0
    depth_cu = 0
    for idx, ch in enumerate(text):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and in_double:
            escaped = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif not in_single and not in_double:
            if ch == "[":
                depth_sq += 1
            elif ch == "]":
                depth_sq -= 1
            elif ch == "{":
                depth_cu += 1
            elif ch == "}":
                depth_cu -= 1
            elif ch == ":" and depth_sq == 0 and depth_cu == 0:
                if idx + 1 == len(text) or text[idx + 1].isspace():
                    return idx
    return -1


def _parse_scalar(raw: str) -> Any:
    val = raw.strip()
    if val == "" or val in {"null", "Null", "NULL", "~"}:
        return None
    if val in {"true", "True", "TRUE"}:
        return True
    if val in {"false", "False", "FALSE"}:
        return False
    if val.startswith('"') and val.endswith('"') and len(val) >= 2:
        return json.loads(val)
    if val.startswith("'") and val.endswith("'") and len(val) >= 2:
        return val[1:-1].replace("''", "'")
    if val.startswith("[") and val.endswith("]"):
        inner = val[1:-1].strip()
        if not inner:
            return []
        return [_parse_scalar(part) for part in _split_inline_items(inner)]
    if val.startswith("{") and val.endswith("}"):
        inner = val[1:-1].strip()
        if not inner:
            return {}
        out: dict[str, Any] = {}
        for part in _split_inline_items(inner):
            cidx = _find_colon(part)
            if cidx < 0:
                raise YamlParseError(f"非法行内字典项: {part!r}")
            k = str(_parse_scalar(part[:cidx].strip()))
            out[k] = _parse_scalar(part[cidx + 1:].strip())
        return out
    if re.fullmatch(r"[+-]?\d+", val):
        return int(val)
    if re.fullmatch(r"[+-]?(\d+\.\d*|\.\d+)([eE][+-]?\d+)?", val):
        return float(val)
    return val


def _fallback_parse_yaml(text: str) -> Any:
    lines: list[tuple[int, int, str]] = []
    for lineno, raw in enumerate(text.splitlines(), 1):
        if "\t" in raw[: len(raw) - len(raw.lstrip(" \t"))]:
            raise YamlParseError(f"第 {lineno} 行缩进包含 Tab，请使用空格")
        cleaned = _strip_comment(raw)
        if not cleaned.strip():
            continue
        indent = len(cleaned) - len(cleaned.lstrip(" "))
        lines.append((lineno, indent, cleaned.strip()))

    if not lines:
        return {}

    def parse_block(idx: int, min_indent: int) -> tuple[Any, int]:
        lineno, indent, content = lines[idx]
        if content.startswith("- ") or content == "-":
            return parse_seq(idx, indent)
        return parse_map(idx, indent)

    def parse_seq(idx: int, seq_indent: int) -> tuple[list[Any], int]:
        result: list[Any] = []
        n = len(lines)
        while idx < n:
            lineno, indent, content = lines[idx]
            if indent < seq_indent:
                break
            if indent > seq_indent or not (content.startswith("- ") or content == "-"):
                break
            rest = content[2:].strip() if content.startswith("- ") else ""
            idx += 1
            if not rest:
                if idx < n and lines[idx][1] > seq_indent:
                    item, idx = parse_block(idx, lines[idx][1])
                    result.append(item)
                else:
                    result.append(None)
                continue

            cidx = _find_colon(rest)
            if cidx >= 0:
                item_map: dict[str, Any] = {}
                key = str(_parse_scalar(rest[:cidx].strip()))
                val_part = rest[cidx + 1:].strip()
                item_indent = seq_indent + 2
                if val_part:
                    item_map[key] = _parse_scalar(val_part)
                elif idx < n and lines[idx][1] > item_indent:
                    item_map[key], idx = parse_block(idx, lines[idx][1])
                else:
                    item_map[key] = None
                if idx < n and lines[idx][1] >= item_indent and not lines[idx][2].startswith("- "):
                    extra, idx = parse_map(idx, lines[idx][1])
                    item_map.update(extra)
                result.append(item_map)
            else:
                result.append(_parse_scalar(rest))
        return result, idx

    def parse_map(idx: int, map_indent: int) -> tuple[dict[str, Any], int]:
        result: dict[str, Any] = {}
        n = len(lines)
        while idx < n:
            lineno, indent, content = lines[idx]
            if indent < map_indent:
                break
            if indent > map_indent:
                raise YamlParseError(f"第 {lineno} 行意外缩进: {content!r}")
            if content.startswith("- ") or content == "-":
                break
            cidx = _find_colon(content)
            if cidx < 0:
                raise YamlParseError(f"第 {lineno} 行缺少键值分隔符 ':': {content!r}")
            key = str(_parse_scalar(content[:cidx].strip()))
            val_part = content[cidx + 1:].strip()
            idx += 1
            if val_part:
                result[key] = _parse_scalar(val_part)
            elif idx < n and lines[idx][1] > map_indent:
                child, idx = parse_block(idx, lines[idx][1])
                result[key] = child
            else:
                result[key] = None
        return result, idx

    parsed, next_idx = parse_block(0, lines[0][1])
    if next_idx != len(lines):
        lineno = lines[next_idx][0]
        raise YamlParseError(f"第 {lineno} 行存在未消费的顶层内容")
    return parsed


def load_yaml_file(path: Path) -> Any:
    text = path.read_text(encoding="utf-8")
    if _pyyaml is not None:
        data = _pyyaml.safe_load(text)
        return {} if data is None else data
    return _fallback_parse_yaml(text)


# ======================================================================================
# 校验结果模型与辅助函数
# ======================================================================================

@dataclass
class ValidationReport:
    project_file: str
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    stats: dict[str, int] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return len(self.errors) == 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "project_file": self.project_file,
            "stats": self.stats,
            "errors": self.errors,
            "warnings": self.warnings,
        }


def _check_id(value: Any, ctx: str, report: ValidationReport) -> str | None:
    if not isinstance(value, str) or not ID_RE.match(value):
        report.errors.append(f"{ctx}: 非法 ID {value!r}（需匹配 ^[a-z][a-z0-9_]*$）")
        return None
    return value


def _expand_asset_paths(base_dir: Path, entries: Any, section: str, report: ValidationReport) -> list[Path]:
    if entries is None:
        return []
    if not isinstance(entries, list):
        report.errors.append(f"project.yaml::assets.{section} 必须是路径列表")
        return []
    resolved: list[Path] = []
    for item in entries:
        if not isinstance(item, str):
            report.errors.append(f"project.yaml::assets.{section} 包含非字符串路径: {item!r}")
            continue
        p = (base_dir / item).resolve()
        if p.is_dir():
            files = sorted(list(p.glob("*.yaml")) + list(p.glob("*.yml")))
            if not files:
                report.warnings.append(f"assets.{section} 目录为空: {item}")
            resolved.extend(files)
        elif p.is_file():
            resolved.append(p)
        else:
            report.errors.append(f"assets.{section} 引用文件不存在: {item}")
    return resolved


def _resolve_area_ref(
    ref: Any,
    default_screen: str | None,
    areas_by_screen: dict[str, set[str]],
    ctx: str,
    report: ValidationReport,
) -> None:
    if not isinstance(ref, str) or not ref.strip():
        report.errors.append(f"{ctx}: area 引用必须为非空字符串")
        return
    if "." in ref:
        screen_id, area_id = ref.split(".", 1)
    elif default_screen:
        screen_id, area_id = default_screen, ref
    else:
        report.errors.append(f"{ctx}: 跨文件 area 引用 {ref!r} 必须采用 '<screen_id>.<area_id>' 形式")
        return
    if screen_id not in areas_by_screen:
        report.errors.append(f"{ctx}: 引用的 screen {screen_id!r} 未定义（来自 {ref!r}）")
        return
    if area_id not in areas_by_screen[screen_id]:
        report.errors.append(f"{ctx}: screen {screen_id!r} 中未定义 area {area_id!r}（来自 {ref!r}）")


def _validate_action_and_converge(
    action: Any,
    converge: Any,
    default_screen: str | None,
    screens: set[str],
    areas_by_screen: dict[str, set[str]],
    ctx: str,
    report: ValidationReport,
) -> None:
    if not isinstance(action, dict):
        report.errors.append(f"{ctx}: 缺少合法 action 对象")
        return
    action_type = action.get("type")
    if isinstance(action_type, str) and action_type.lower() in FORBIDDEN_SLEEP_ACTIONS:
        report.errors.append(
            f"{ctx}: 违反原则 3（禁止盲等）——禁止使用 {action_type!r} 动作，请改为视觉收敛条件 converge"
        )
        return
    if action_type not in VALID_ACTION_TYPES:
        report.errors.append(f"{ctx}: 未知 action.type={action_type!r}（允许: {sorted(VALID_ACTION_TYPES)}）")
        return
    for bad_key in ("sleep", "sleep_ms", "delay", "delay_ms", "wait_ms"):
        if bad_key in action:
            report.errors.append(f"{ctx}: 违反原则 3（禁止盲等）——action 中禁止字段 {bad_key!r}")

    if "area" in action and action["area"] is not None:
        _resolve_area_ref(action["area"], default_screen, areas_by_screen, f"{ctx}.action", report)
    if "from_area" in action and action["from_area"] is not None:
        _resolve_area_ref(action["from_area"], default_screen, areas_by_screen, f"{ctx}.action.from_area", report)
    if "to_area" in action and action["to_area"] is not None:
        _resolve_area_ref(action["to_area"], default_screen, areas_by_screen, f"{ctx}.action.to_area", report)

    if action_type != "noop":
        if not isinstance(converge, dict):
            report.errors.append(f"{ctx}: 非 noop 动作必须声明视觉收敛条件 converge（禁止开环盲推）")
            return
        if not any(k in converge and converge[k] is not None for k in CONVERGE_KEYS):
            report.errors.append(
                f"{ctx}.converge: 至少需声明一项视觉/状态收敛条件（{sorted(CONVERGE_KEYS)}）"
            )
        timeout_ms = converge.get("timeout_ms")
        if not isinstance(timeout_ms, (int, float)) or timeout_ms <= 0:
            report.errors.append(f"{ctx}.converge.timeout_ms 必须为正数")
        if "stable_frames" in converge:
            sf = converge["stable_frames"]
            if not isinstance(sf, int) or sf < 1:
                report.errors.append(f"{ctx}.converge.stable_frames 必须为 >= 1 的整数")
        if "until_screen" in converge and converge["until_screen"] is not None:
            sc = converge["until_screen"]
            if sc not in screens:
                report.errors.append(f"{ctx}.converge.until_screen: 未定义 screen {sc!r}")
        if "until_area_present" in converge and converge["until_area_present"] is not None:
            _resolve_area_ref(
                converge["until_area_present"], None, areas_by_screen, f"{ctx}.converge.until_area_present", report
            )
        if "until_area_absent" in converge and converge["until_area_absent"] is not None:
            _resolve_area_ref(
                converge["until_area_absent"], None, areas_by_screen, f"{ctx}.converge.until_area_absent", report
            )


def _validate_checks(
    checks: Any,
    screens: set[str],
    areas_by_screen: dict[str, set[str]],
    probe_ids: set[str],
    ctx: str,
    report: ValidationReport,
) -> None:
    if checks is None:
        return
    if not isinstance(checks, list):
        report.errors.append(f"{ctx}.checks 必须为列表")
        return
    for idx, chk in enumerate(checks):
        cctx = f"{ctx}.checks[{idx}]"
        if not isinstance(chk, dict):
            report.errors.append(f"{cctx}: 必须为对象")
            continue
        _check_id(chk.get("id"), f"{cctx}.id", report)
        source = chk.get("source")
        if source == "visual":
            if "screen" in chk and chk["screen"] is not None and chk["screen"] not in screens:
                report.errors.append(f"{cctx}.screen: 未定义 screen {chk['screen']!r}")
            if "area" in chk and chk["area"] is not None:
                _resolve_area_ref(chk["area"], None, areas_by_screen, f"{cctx}.area", report)
        elif source == "probe":
            if chk.get("read_only") is not True:
                report.errors.append(f"{cctx}: 违反原则 4——probe 旁路断言必须显式声明 read_only: true")
            pid = chk.get("probe_id")
            if not isinstance(pid, str) or not pid:
                report.errors.append(f"{cctx}: probe 断言必须声明 probe_id")
            elif probe_ids and pid not in probe_ids:
                report.errors.append(f"{cctx}: 引用的 probe_id {pid!r} 未在 project.yaml::adapters.probes 中声明")
        else:
            report.errors.append(f"{cctx}.source 必须为 'visual' 或 'probe'，实际为 {source!r}")


# ======================================================================================
# 工程级全量离线校验主流程
# ======================================================================================

def validate_project(project_path: Path, allow_missing_templates: bool = False) -> ValidationReport:
    project_path = project_path.resolve()
    report = ValidationReport(project_file=str(project_path))
    if not project_path.is_file():
        report.errors.append(f"工程清单文件不存在: {project_path}")
        return report

    base_dir = project_path.parent
    try:
        proj = load_yaml_file(project_path)
    except Exception as exc:
        report.errors.append(f"解析 {project_path.name} 失败: {exc}")
        return report

    if not isinstance(proj, dict):
        report.errors.append("project.yaml 顶层必须为映射对象")
        return report

    if proj.get("schema_version") != SCHEMA_VERSION:
        report.errors.append(f"project.yaml::schema_version 必须为 {SCHEMA_VERSION}")
    _check_id(proj.get("project_id"), "project.yaml::project_id", report)

    viewport = proj.get("logical_viewport")
    if not isinstance(viewport, dict):
        report.errors.append("project.yaml 缺少 logical_viewport 对象")
    else:
        for dim in ("width", "height"):
            v = viewport.get(dim)
            if not isinstance(v, (int, float)) or v <= 0:
                report.errors.append(f"project.yaml::logical_viewport.{dim} 必须为正数")
        if viewport.get("coord_mode") not in {"logical", "normalized"}:
            report.errors.append("project.yaml::logical_viewport.coord_mode 必须为 'logical' 或 'normalized'")

    probe_ids: set[str] = set()
    adapters = proj.get("adapters") or {}
    if isinstance(adapters, dict):
        for idx, probe in enumerate(adapters.get("probes") or []):
            pctx = f"project.yaml::adapters.probes[{idx}]"
            if not isinstance(probe, dict):
                report.errors.append(f"{pctx}: 必须为对象")
                continue
            pid = _check_id(probe.get("id"), f"{pctx}.id", report)
            if probe.get("read_only") is not True:
                report.errors.append(f"{pctx}: 违反原则 4——探针声明必须显式设置 read_only: true")
            if pid:
                probe_ids.add(pid)

    assets = proj.get("assets")
    if not isinstance(assets, dict):
        report.errors.append("project.yaml 缺少 assets 声明段")
        return report

    screen_files = _expand_asset_paths(base_dir, assets.get("screens"), "screens", report)
    route_files = _expand_asset_paths(base_dir, assets.get("routes"), "routes", report)
    overlay_files = _expand_asset_paths(base_dir, assets.get("overlays"), "overlays", report)
    recover_files = _expand_asset_paths(base_dir, assets.get("recovers"), "recovers", report)
    profile_files = _expand_asset_paths(base_dir, assets.get("profiles"), "profiles", report)
    suite_files = _expand_asset_paths(base_dir, assets.get("suites"), "suites", report)

    # ---- Pass 1: 收集全部 Screen 与 Area 符号表 ----
    screens: dict[str, tuple[dict[str, Any], str]] = {}
    areas_by_screen: dict[str, set[str]] = {}

    for sf in screen_files:
        try:
            doc = load_yaml_file(sf)
        except Exception as exc:
            report.errors.append(f"{sf.name}: YAML 解析失败: {exc}")
            continue
        if not isinstance(doc, dict) or doc.get("schema_version") != SCHEMA_VERSION:
            report.errors.append(f"{sf.name}: 缺少合法 schema_version={SCHEMA_VERSION}")
            continue
        items = doc.get("screens")
        if not isinstance(items, list):
            report.errors.append(f"{sf.name}: 缺少 screens 列表")
            continue
        for idx, sc in enumerate(items):
            sctx = f"{sf.name}::screens[{idx}]"
            if not isinstance(sc, dict):
                report.errors.append(f"{sctx}: 必须为对象")
                continue
            sid = _check_id(sc.get("id"), f"{sctx}.id", report)
            if not sid:
                continue
            if sid in screens:
                report.errors.append(f"{sctx}: 重复的 screen id {sid!r}")
                continue
            tier = sc.get("tier", "hot")
            if tier not in VALID_TIERS:
                report.errors.append(f"{sctx}.tier 必须为 hot/cold，实际为 {tier!r}")
            areas = sc.get("areas")
            if not isinstance(areas, dict) or not areas:
                report.errors.append(f"{sctx}: 必须至少声明一个 area")
                areas = {}
            area_names: set[str] = set()
            for aid, adef in areas.items():
                actx = f"{sf.name}::{sid}.areas.{aid}"
                _check_id(aid, actx, report)
                area_names.add(aid)
                if not isinstance(adef, dict):
                    report.errors.append(f"{actx}: area 必须为对象")
                    continue
                rect = adef.get("rect")
                if (
                    not isinstance(rect, list)
                    or len(rect) != 4
                    or not all(isinstance(v, (int, float)) for v in rect)
                    or rect[2] <= 0
                    or rect[3] <= 0
                ):
                    report.errors.append(f"{actx}.rect 必须为 [x, y, w, h] 且 w>0, h>0")
                anchor = adef.get("anchor")
                if anchor is not None and anchor not in VALID_ANCHORS:
                    report.errors.append(f"{actx}.anchor 非法值 {anchor!r}")
                matcher = adef.get("matcher")
                if not isinstance(matcher, dict):
                    report.errors.append(f"{actx}: 缺少 matcher 对象")
                    continue
                mtype = matcher.get("type")
                if mtype not in VALID_MATCHER_TYPES:
                    report.errors.append(f"{actx}.matcher.type 非法值 {mtype!r}")
                elif mtype == "template":
                    tpath = matcher.get("path")
                    if not isinstance(tpath, str) or not tpath:
                        report.errors.append(f"{actx}.matcher.path 不能为空")
                    else:
                        full_tpl = (base_dir / tpath).resolve()
                        if not full_tpl.is_file():
                            msg = f"{actx}: 模板文件不存在: {tpath}"
                            if allow_missing_templates:
                                report.warnings.append(f"[骨架模式允许缺图] {msg}")
                            else:
                                report.errors.append(msg)
                    thr = matcher.get("threshold")
                    if thr is not None and (not isinstance(thr, (int, float)) or not (0.0 <= thr <= 1.0)):
                        report.errors.append(f"{actx}.matcher.threshold 必须在 [0.0, 1.0]")
                elif mtype == "ocr":
                    if not matcher.get("text") and not matcher.get("pattern"):
                        report.errors.append(f"{actx}.matcher: ocr 类型必须声明 text 或 pattern")
                elif mtype == "semantic":
                    if not matcher.get("prompt"):
                        report.errors.append(f"{actx}.matcher: semantic 类型必须声明 prompt")
                mtier = matcher.get("tier")
                if mtier is not None and mtier not in VALID_TIERS:
                    report.errors.append(f"{actx}.matcher.tier 必须为 hot/cold")

            screens[sid] = (sc, sf.name)
            areas_by_screen[sid] = area_names

    screen_ids = set(screens.keys())

    # ---- Pass 1b: 校验 Screen.match 跨 Screen 区域引用 ----
    for sid, (sc, fname) in screens.items():
        match = sc.get("match")
        if not isinstance(match, dict):
            report.errors.append(f"{fname}::{sid}: 缺少 match 判定块")
            continue
        has_cond = False
        for group in ("all_of", "any_of", "none_of"):
            conds = match.get(group)
            if conds is None:
                continue
            if not isinstance(conds, list):
                report.errors.append(f"{fname}::{sid}.match.{group} 必须为列表")
                continue
            if conds:
                has_cond = True
            for idx, cond in enumerate(conds):
                cctx = f"{fname}::{sid}.match.{group}[{idx}]"
                if not isinstance(cond, dict) or "area" not in cond:
                    report.errors.append(f"{cctx}: 必须为包含 area 的对象")
                    continue
                _resolve_area_ref(cond["area"], sid, areas_by_screen, cctx, report)
        if not has_cond:
            report.errors.append(f"{fname}::{sid}.match 至少需声明一项 all_of / any_of 条件")

    # ---- Pass 2: 校验 Overlay（强制正交于 Route）----
    overlay_ids: set[str] = set()
    for of in overlay_files:
        try:
            doc = load_yaml_file(of)
        except Exception as exc:
            report.errors.append(f"{of.name}: YAML 解析失败: {exc}")
            continue
        if not isinstance(doc, dict) or doc.get("schema_version") != SCHEMA_VERSION:
            report.errors.append(f"{of.name}: 缺少合法 schema_version={SCHEMA_VERSION}")
            continue
        for idx, ov in enumerate(doc.get("overlays") or []):
            octx = f"{of.name}::overlays[{idx}]"
            if not isinstance(ov, dict):
                report.errors.append(f"{octx}: 必须为对象")
                continue
            oid = _check_id(ov.get("id"), f"{octx}.id", report)
            if oid:
                if oid in overlay_ids:
                    report.errors.append(f"{octx}: 重复的 overlay id {oid!r}")
                overlay_ids.add(oid)
            bad_ortho = FORBIDDEN_OVERLAY_KEYS & set(ov.keys())
            if bad_ortho:
                report.errors.append(
                    f"{octx}: 违反原则 2（正交性）——Overlay 禁止包含 Route 耦合字段 {sorted(bad_ortho)}"
                )
            if ov.get("tier", "hot") not in VALID_TIERS:
                report.errors.append(f"{octx}.tier 必须为 hot/cold")
            if not isinstance(ov.get("priority"), int):
                report.errors.append(f"{octx}.priority 必须为整数")
            if not isinstance(ov.get("max_retries"), int) or ov["max_retries"] < 1:
                report.errors.append(f"{octx}.max_retries 必须为 >= 1 的整数")
            detect = ov.get("detect")
            if not isinstance(detect, dict):
                report.errors.append(f"{octx}: 缺少 detect 声明")
            else:
                if "screen" in detect and detect["screen"] not in screen_ids:
                    report.errors.append(f"{octx}.detect.screen: 未定义 screen {detect['screen']!r}")
                if "area" in detect:
                    _resolve_area_ref(detect["area"], None, areas_by_screen, f"{octx}.detect.area", report)
            dismiss = ov.get("dismiss")
            if not isinstance(dismiss, list) or not dismiss:
                report.errors.append(f"{octx}: dismiss 必须为非空动作列表")
            else:
                for didx, step in enumerate(dismiss):
                    if not isinstance(step, dict):
                        report.errors.append(f"{octx}.dismiss[{didx}]: 必须为对象")
                        continue
                    _validate_action_and_converge(
                        step.get("action"),
                        step.get("converge"),
                        detect.get("screen") if isinstance(detect, dict) else None,
                        screen_ids,
                        areas_by_screen,
                        f"{octx}.dismiss[{didx}]",
                        report,
                    )

    # ---- Pass 3: 校验 Recover（正交归位）----
    recover_ids: set[str] = set()
    for rf in recover_files:
        try:
            doc = load_yaml_file(rf)
        except Exception as exc:
            report.errors.append(f"{rf.name}: YAML 解析失败: {exc}")
            continue
        if not isinstance(doc, dict) or doc.get("schema_version") != SCHEMA_VERSION:
            report.errors.append(f"{rf.name}: 缺少合法 schema_version={SCHEMA_VERSION}")
            continue
        for idx, rec in enumerate(doc.get("recovers") or []):
            rctx = f"{rf.name}::recovers[{idx}]"
            if not isinstance(rec, dict):
                report.errors.append(f"{rctx}: 必须为对象")
                continue
            rid = _check_id(rec.get("id"), f"{rctx}.id", report)
            if rid:
                if rid in recover_ids:
                    report.errors.append(f"{rctx}: 重复的 recover id {rid!r}")
                recover_ids.add(rid)
            target = rec.get("target_screen")
            if target not in screen_ids:
                report.errors.append(f"{rctx}.target_screen: 未定义 screen {target!r}")
            if not isinstance(rec.get("max_steps"), int) or rec["max_steps"] < 1:
                report.errors.append(f"{rctx}.max_steps 必须为 >= 1 的整数")
            esc = rec.get("fallback_escalation")
            if esc not in VALID_ESCALATIONS:
                report.errors.append(f"{rctx}.fallback_escalation 非法值 {esc!r}")
            rules = rec.get("rules")
            if not isinstance(rules, list) or not rules:
                report.errors.append(f"{rctx}: rules 必须为非空列表")
            else:
                for kidx, rule in enumerate(rules):
                    kctx = f"{rctx}.rules[{kidx}]"
                    if not isinstance(rule, dict):
                        report.errors.append(f"{kctx}: 必须为对象")
                        continue
                    ws = rule.get("when_screen")
                    if ws != "any_unknown" and ws not in screen_ids:
                        report.errors.append(f"{kctx}.when_screen: 未定义 screen {ws!r}")
                    _validate_action_and_converge(
                        rule.get("action"),
                        rule.get("converge"),
                        None if ws == "any_unknown" else ws,
                        screen_ids,
                        areas_by_screen,
                        kctx,
                        report,
                    )

    # ---- Pass 4: 校验 Profile（5b 旁路观测，强制只读正交）----
    profile_ids: set[str] = set()
    for pf in profile_files:
        try:
            doc = load_yaml_file(pf)
        except Exception as exc:
            report.errors.append(f"{pf.name}: YAML 解析失败: {exc}")
            continue
        if not isinstance(doc, dict) or doc.get("schema_version") != SCHEMA_VERSION:
            report.errors.append(f"{pf.name}: 缺少合法 schema_version={SCHEMA_VERSION}")
            continue
        for idx, prof in enumerate(doc.get("profiles") or []):
            pctx = f"{pf.name}::profiles[{idx}]"
            if not isinstance(prof, dict):
                report.errors.append(f"{pctx}: 必须为对象")
                continue
            pid = _check_id(prof.get("id"), f"{pctx}.id", report)
            if pid:
                if pid in profile_ids:
                    report.errors.append(f"{pctx}: 重复的 profile id {pid!r}")
                profile_ids.add(pid)
            if prof.get("read_only") is not True:
                report.errors.append(f"{pctx}: 违反原则 2/4——旁路观测 Profile 必须显式声明 read_only: true")
            bad_prof = FORBIDDEN_PROFILE_KEYS & set(prof.keys())
            if bad_prof:
                report.errors.append(f"{pctx}: 旁路观测 Profile 禁止包含输入/控制字段 {sorted(bad_prof)}")
            for phase in prof.get("subscribe_phases") or []:
                if phase not in VALID_PHASES:
                    report.errors.append(f"{pctx}.subscribe_phases 包含未知事件 {phase!r}")
            for didx, det in enumerate(prof.get("detectors") or []):
                dctx = f"{pctx}.detectors[{didx}]"
                if not isinstance(det, dict):
                    report.errors.append(f"{dctx}: 必须为对象")
                    continue
                _check_id(det.get("id"), f"{dctx}.id", report)
                bad_det = FORBIDDEN_PROFILE_KEYS & set(det.keys())
                if bad_det:
                    report.errors.append(f"{dctx}: 旁路检测器禁止包含输入动作字段 {sorted(bad_det)}")

    # ---- Pass 5: 校验 Route 状态机（引用、连通性、反盲等、双源断言）----
    route_ids: set[str] = set()
    for rtf in route_files:
        try:
            doc = load_yaml_file(rtf)
        except Exception as exc:
            report.errors.append(f"{rtf.name}: YAML 解析失败: {exc}")
            continue
        if not isinstance(doc, dict) or doc.get("schema_version") != SCHEMA_VERSION:
            report.errors.append(f"{rtf.name}: 缺少合法 schema_version={SCHEMA_VERSION}")
            continue
        for idx, rt in enumerate(doc.get("routes") or []):
            rctx = f"{rtf.name}::routes[{idx}]"
            if not isinstance(rt, dict):
                report.errors.append(f"{rctx}: 必须为对象")
                continue
            rtid = _check_id(rt.get("id"), f"{rctx}.id", report)
            if rtid:
                if rtid in route_ids:
                    report.errors.append(f"{rctx}: 重复的 route id {rtid!r}")
                route_ids.add(rtid)
            es = rt.get("entry_screen")
            if es not in screen_ids:
                report.errors.append(f"{rctx}.entry_screen: 未定义 screen {es!r}")
            rp = rt.get("recover_profile")
            if rp is not None and rp not in recover_ids:
                report.errors.append(f"{rctx}.recover_profile: 未定义 recover {rp!r}")

            states = rt.get("states")
            if not isinstance(states, dict) or not states:
                report.errors.append(f"{rctx}: states 必须为非空状态字典")
                continue
            entry = rt.get("entry")
            if entry not in states:
                report.errors.append(f"{rctx}.entry: 起始状态 {entry!r} 未在 states 中定义")

            edges: dict[str, list[str]] = {}
            for st_name, st_def in states.items():
                stctx = f"{rtf.name}::{rtid or idx}.states.{st_name}"
                _check_id(st_name, stctx, report)
                if not isinstance(st_def, dict):
                    report.errors.append(f"{stctx}: 状态定义必须为对象")
                    continue
                exp_sc = st_def.get("expect_screen")
                if exp_sc not in screen_ids:
                    report.errors.append(f"{stctx}.expect_screen: 未定义 screen {exp_sc!r}")
                _validate_action_and_converge(
                    st_def.get("action"),
                    st_def.get("converge"),
                    exp_sc if exp_sc in screen_ids else None,
                    screen_ids,
                    areas_by_screen,
                    stctx,
                    report,
                )
                _validate_checks(st_def.get("checks"), screen_ids, areas_by_screen, probe_ids, stctx, report)

                nexts: list[str] = []
                for trans_key in ("on_success", "on_fail"):
                    target = st_def.get(trans_key)
                    if target is None:
                        if trans_key == "on_success":
                            report.errors.append(f"{stctx}: 必须声明 on_success（下一状态名或 'END'）")
                        continue
                    if target != "END" and target not in states:
                        report.errors.append(f"{stctx}.{trans_key}: 目标状态 {target!r} 未定义")
                    elif target in states:
                        nexts.append(target)
                edges[st_name] = nexts

            if entry in states:
                visited: set[str] = set()
                stack = [entry]
                while stack:
                    cur = stack.pop()
                    if cur in visited:
                        continue
                    visited.add(cur)
                    stack.extend(edges.get(cur, []))
                unreachable = sorted(set(states.keys()) - visited)
                if unreachable:
                    report.warnings.append(f"{rctx}: 存在不可达孤立状态 {unreachable}")

    # ---- Pass 6: 校验 Suite 编排层 ----
    suite_ids: set[str] = set()
    for suf in suite_files:
        try:
            doc = load_yaml_file(suf)
        except Exception as exc:
            report.errors.append(f"{suf.name}: YAML 解析失败: {exc}")
            continue
        if not isinstance(doc, dict) or doc.get("schema_version") != SCHEMA_VERSION:
            report.errors.append(f"{suf.name}: 缺少合法 schema_version={SCHEMA_VERSION}")
            continue
        for idx, su in enumerate(doc.get("suites") or []):
            suctx = f"{suf.name}::suites[{idx}]"
            if not isinstance(su, dict):
                report.errors.append(f"{suctx}: 必须为对象")
                continue
            suid = _check_id(su.get("id"), f"{suctx}.id", report)
            if suid:
                if suid in suite_ids:
                    report.errors.append(f"{suctx}: 重复的 suite id {suid!r}")
                suite_ids.add(suid)
            dr = su.get("default_recover")
            if dr is not None and dr not in recover_ids:
                report.errors.append(f"{suctx}.default_recover: 未定义 recover {dr!r}")
            ovs = su.get("overlays")
            if isinstance(ovs, list):
                for oid in ovs:
                    if oid not in overlay_ids:
                        report.errors.append(f"{suctx}.overlays: 未定义 overlay {oid!r}")
            elif ovs is not None and ovs != "all":
                report.errors.append(f"{suctx}.overlays 必须为 overlay ID 列表或 'all'")
            for pid in su.get("profiles") or []:
                if pid not in profile_ids:
                    report.errors.append(f"{suctx}.profiles: 未定义 profile {pid!r}")
            if su.get("on_blocked") not in VALID_BLOCKED_POLICIES:
                report.errors.append(f"{suctx}.on_blocked 必须为 {sorted(VALID_BLOCKED_POLICIES)}")
            cases = su.get("cases")
            if not isinstance(cases, list) or not cases:
                report.errors.append(f"{suctx}.cases 必须为非空用例列表")
            else:
                case_ids: set[str] = set()
                for cidx, case in enumerate(cases):
                    cctx = f"{suctx}.cases[{cidx}]"
                    if not isinstance(case, dict):
                        report.errors.append(f"{cctx}: 必须为对象")
                        continue
                    cid = _check_id(case.get("id"), f"{cctx}.id", report)
                    if cid:
                        if cid in case_ids:
                            report.errors.append(f"{cctx}: 套件内重复 case id {cid!r}")
                        case_ids.add(cid)
                    if case.get("route") not in route_ids:
                        report.errors.append(f"{cctx}.route: 未定义 route {case.get('route')!r}")
                    if "on_blocked" in case and case["on_blocked"] not in VALID_BLOCKED_POLICIES:
                        report.errors.append(f"{cctx}.on_blocked 非法值 {case['on_blocked']!r}")
                    _validate_checks(case.get("checks"), screen_ids, areas_by_screen, probe_ids, cctx, report)

    report.stats = {
        "screens": len(screen_ids),
        "areas": sum(len(a) for a in areas_by_screen.values()),
        "routes": len(route_ids),
        "overlays": len(overlay_ids),
        "recovers": len(recover_ids),
        "profiles": len(profile_ids),
        "suites": len(suite_ids),
    }
    return report


# ======================================================================================
# 内置自测（验证模板正例 + 五大原则反例拦截）
# ======================================================================================

def run_self_test() -> int:
    skill_root = Path(__file__).resolve().parent.parent
    template_proj = skill_root / "templates" / "project.yaml"

    # 1) 正例：骨架模板在 --allow-missing-templates 下必须 0 错误通过
    rep_tpl = validate_project(template_proj, allow_missing_templates=True)
    assert rep_tpl.ok, f"模板骨架校验应通过，但发现错误: {rep_tpl.errors}"
    assert rep_tpl.stats["screens"] >= 4 and rep_tpl.stats["routes"] >= 1

    # 2) 反例：严格模式缺少模板图应拦截
    rep_strict = validate_project(template_proj, allow_missing_templates=False)
    assert not rep_strict.ok and any("模板文件不存在" in e for e in rep_strict.errors), "严格模式应拦截缺失模板图"

    # 3) 反例：悬空引用 / 非法 sleep / Overlay 越界耦合 Route / Profile 非只读 / Probe 非只读
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "project.yaml").write_text(
            """schema_version: 1
project_id: negative_test
logical_viewport:
  width: 1280
  height: 720
  coord_mode: logical
assets:
  screens: [screen.yaml]
  routes: [route.yaml]
  overlays: [overlay.yaml]
  profiles: [profile.yaml]
adapters:
  probes:
    - id: bad_probe
      read_only: false
""",
            encoding="utf-8",
        )
        (root / "screen.yaml").write_text(
            """schema_version: 1
screens:
  - id: home
    match:
      all_of:
        - area: home.btn
    areas:
      btn:
        rect: [10, 10, 100, 40]
        matcher:
          type: ocr
          text: "Start"
""",
            encoding="utf-8",
        )
        (root / "route.yaml").write_text(
            """schema_version: 1
routes:
  - id: bad_route
    entry_screen: missing_screen
    entry: step_a
    states:
      step_a:
        expect_screen: home
        action:
          type: sleep
          duration_ms: 1000
        checks:
          - id: c1
            source: probe
            probe_id: bad_probe
            read_only: false
        on_success: ghost_state
""",
            encoding="utf-8",
        )
        (root / "overlay.yaml").write_text(
            """schema_version: 1
overlays:
  - id: bad_overlay
    priority: 10
    max_retries: 2
    next_state: step_a
    detect:
      screen: home
    dismiss:
      - action:
          type: tap
          area: home.nonexistent_area
""",
            encoding="utf-8",
        )
        (root / "profile.yaml").write_text(
            """schema_version: 1
profiles:
  - id: bad_profile
    read_only: false
    action:
      type: tap
    subscribe_phases:
      - state_enter
""",
            encoding="utf-8",
        )

        rep_neg = validate_project(root / "project.yaml", allow_missing_templates=True)
        joined = "\n".join(rep_neg.errors)
        assert not rep_neg.ok, "反例集合应校验失败"
        for expected_kw in (
            "禁止盲等",
            "正交性",
            "read_only: true",
            "missing_screen",
            "nonexistent_area",
            "ghost_state",
        ):
            assert expected_kw in joined, f"反例未捕获关键字 {expected_kw!r}，实际错误:\n{joined}"

    print(
        f"SELF-TEST PASS (parser={'PyYAML' if _pyyaml else 'stdlib-fallback'}, "
        f"template_stats={rep_tpl.stats})"
    )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="跨平台视觉闭环自动测试 - 声明式 YAML 资产离线静态校验器"
    )
    parser.add_argument("project", nargs="?", help="project.yaml 路径")
    parser.add_argument(
        "--strict",
        action="store_true",
        help="严格模式（默认）：要求所有模板图片真实存在，且将警告视为非致命信息",
    )
    parser.add_argument(
        "--allow-missing-templates",
        action="store_true",
        help="骨架联调模式：允许模板图片尚未落盘（降级为 warning）",
    )
    parser.add_argument("--json", action="store_true", help="以 JSON 格式输出结果")
    parser.add_argument("--self-test", action="store_true", help="运行内置正反例自测")
    args = parser.parse_args()

    if args.self_test:
        return run_self_test()

    if not args.project:
        parser.error("请提供 project.yaml 路径，或使用 --self-test")

    report = validate_project(
        Path(args.project),
        allow_missing_templates=args.allow_missing_templates and not args.strict,
    )

    if args.json:
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    else:
        status = "PASS" if report.ok else "FAIL"
        print(f"[{status}] {report.project_file}")
        print(f"Stats: {json.dumps(report.stats, ensure_ascii=False)}")
        if report.warnings:
            print(f"Warnings ({len(report.warnings)}):")
            for w in report.warnings:
                print(f"  - {w}")
        if report.errors:
            print(f"Errors ({len(report.errors)}):")
            for e in report.errors:
                print(f"  - {e}")

    return 0 if report.ok else 1


if __name__ == "__main__":
    sys.exit(main())
