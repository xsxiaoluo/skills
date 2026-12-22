"""在 Codex 轮次结束时提示最近输入占显式压缩阈值的比例。"""

import json
import os
from pathlib import Path
import sys
import tomllib

BANDS = (60, 75, 85)


def configured_limit(home):
    """总输入不能直接与扣除前缀后的增量阈值比较。"""
    path = home / "config.toml"
    if not path.is_file():
        return
    with path.open("rb") as source:
        config = tomllib.load(source)
    profile = config.get("profiles", {}).get(config.get("profile"), {})
    config.update(profile)
    if config.get("model_auto_compact_token_limit_scope", "total") == "total":
        return config.get("model_auto_compact_token_limit")


def handle(event, home):
    """按对话、压缩周期去重。跨多档只提示最高档，不向模型追加消息。"""
    session = event.get("session_id")
    if not session:
        return
    path = home / "context-reminder" / (session.replace("/", "_") + ".json")
    state = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    hook = event.get("hook_event_name")
    if hook == "PostCompact":
        state = {}
    elif hook == "PostModelRequest":
        if event.get("status") != "completed" or event.get("kind") != "sampling":
            return
        state["input"] = (event.get("token_usage") or {}).get("input_tokens")
        state["turn"] = event.get("turn_id")
    elif hook == "Stop":
        total = state.get("input")
        if not total or state.get("turn") != event.get("turn_id"):
            return
        limit = configured_limit(home)
        if not limit or limit <= 0:
            return
        sent = state.get("band", 0) if state.get("limit") == limit else 0
        band = max((n for n in BANDS if total * 100 >= limit * n and n > sent), default=0)
        if not band:
            return
        state.update(band=band, limit=limit)
        if band >= 85:
            advice = "建议先整理交接摘要，再开新对话处理下一长阶段。"
        elif band >= 75:
            advice = "建议本阶段收尾后交接。"
        else:
            advice = "临近阶段边界时，同一目标可用 /compact，跨阶段可整理交接摘要。"
        message = (
            f"最近输入 {total:,}，约占配置压缩门槛 {limit:,} 的 {total / limit:.1%}"
            f"（达到 {band}% 档）。{advice}"
        )
        print(json.dumps({"systemMessage": message}, ensure_ascii=False))
    else:
        return

    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.write_text(json.dumps(state), encoding="utf-8")


if __name__ == "__main__":
    handle(json.load(sys.stdin), Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex"))
