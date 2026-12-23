"""在 Codex 轮次结束时提示最近输入占显式压缩阈值的比例。"""

import json
import os
from pathlib import Path
import sys
import tomllib


def configured_limit(home, window_percent, runtime):
    """总输入不能直接与扣除前缀后的增量阈值比较。"""
    path = home / "config.toml"
    if not path.is_file():
        return
    with path.open("rb") as source:
        config = tomllib.load(source)
    profile = config.get("profiles", {}).get(config.get("profile"), {})
    config.update(profile)
    if config.get("model_auto_compact_token_limit_scope", "total") != "total":
        return
    limit = config.get("model_auto_compact_token_limit")
    if not window_percent:
        return limit
    # 原合并式 Hook 还按窗口估算压缩点，显式阈值或运行时窗口更低时取较小值。
    estimate = (config.get("model_context_window") or 0) * window_percent // 100
    return min((n for n in (estimate, limit, runtime) if n and n > 0), default=0)


def handle(event, home, settings):
    """按对话、压缩周期去重。跨多档只提示最高档，不向模型追加消息。"""
    session = event.get("session_id")
    if not session:
        return
    path = home / "context-reminder" / (session.replace("/", "_") + ".json")
    if path.exists():
        state = json.loads(path.read_text(encoding="utf-8"))
    else:
        state = {}
        # 迁移旧合并脚本时沿用当前压缩周期已提醒的档位，避免再次提示。
        legacy = home / "context-handoff" / path.name
        if legacy.is_file():
            state["band"] = max(json.loads(legacy.read_text(encoding="utf-8")).get("warned", []), default=0)
    hook = event.get("hook_event_name")
    if hook == "PostCompact":
        state = {}
    elif hook == "PostModelRequest":
        if event.get("status") != "completed" or event.get("kind") != "sampling":
            return
        state["input"] = (event.get("token_usage") or {}).get("input_tokens")
        state["turn"] = event.get("turn_id")
        state["window"] = event.get("model_context_window")
    elif hook == "Stop":
        total = state.get("input")
        if not total or state.get("turn") != event.get("turn_id"):
            return
        runtime = event.get("model_context_window") or state.get("window")
        limit = configured_limit(home, settings["window_percent"], runtime)
        if not limit or limit <= 0:
            return
        sent = state.get("band", 0) if state.get("limit", limit) == limit else 0
        bands = settings["bands_percent"]
        band = max((n for n in bands if total * 100 >= limit * n and n > sent), default=0)
        if not band:
            return
        state.update(band=band, limit=limit)
        if band == bands[-1]:
            advice = "建议收尾后用 $handoff 交接，再开新对话处理下一长阶段。"
        elif band != bands[0]:
            advice = "建议在本阶段收尾后用 $handoff 交接。"
        else:
            advice = "临近阶段边界时，同一目标可用 /compact，跨阶段可用 $handoff。"
        message = (
            f"最近输入 {total:,}，约占预计压缩门槛 {limit:,} 的 {total / limit:.1%}"
            f"（达到 {band}% 档）。{advice}"
        )
        print(json.dumps({"systemMessage": message}, ensure_ascii=False))
    else:
        return

    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.write_text(json.dumps(state), encoding="utf-8")
    path.chmod(0o600)


if __name__ == "__main__":
    from provider_scope import applies
    from register_hooks import DEFAULTS
    event = json.load(sys.stdin)
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    if applies(event, home):
        handle(event, home, DEFAULTS["context"])
