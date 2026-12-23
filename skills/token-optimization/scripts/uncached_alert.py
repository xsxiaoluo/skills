"""可选的 macOS Codex 缓存告警。仅处理已注册的 Hook 事件。"""

import json
import os
from pathlib import Path
import subprocess
import sys

# 标题和内容作为普通参数传入，不将对话名拼进 AppleScript。
SCRIPT = """
on run argv
    set heading to item 1 of argv
    set detailText to item 2 of argv
    display notification detailText with title heading
    if item 3 of argv is "alert" then
        set timeoutSeconds to (item 4 of argv) as integer
        display alert heading message detailText as critical buttons {"知道了"} default button 1 giving up after timeoutSeconds
    end if
end run
"""


def notify(home, session, total, cached, previous, category, streak, mode, settings):
    """先发送一条系统通知，需要弹窗时复用同一份内容，不等待用户确认。"""
    name = ""
    index = home / "session_index.jsonl"
    if index.is_file():
        with index.open(encoding="utf-8") as lines:
            for line in lines:
                if session in line:
                    item = json.loads(line)
                    if item.get("id") == session:
                        name = " ".join((item.get("thread_name") or "").split())[:40]

    issue = "缓存零命中" if cached == 0 else "高额未缓存输入"
    heading = f"Codex 连续 {streak} 次{issue}" if streak >= 2 else f"Codex {issue}"
    if streak > 1 and streak == settings["remind_at"][-1]:
        advice = "建议手动停止当前任务，用 $handoff 交接后再开新对话。"
    elif streak > 1:
        advice = "缓存异常仍在持续，请检查该对话的缓存命中情况。"
    elif mode == "alert":
        advice = "请检查此对话，必要时手动停止并交接。"
    else:
        advice = "请关注下一次请求的缓存命中率。"
    last = "未知" if previous is None else f"{previous:.1%}"
    detail = (
        f"{name or 'Codex 对话'} [{session[-8:]}] · {category}\n"
        f"上次命中率 {last}，本次 {cached / total:.1%}，"
        f"总输入 {total:,}，未缓存 {total - cached:,}。\n{advice}"
    )
    subprocess.Popen(
        ["/usr/bin/osascript", "-e", SCRIPT, heading, detail, mode, str(settings["popup_seconds"])],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def evaluate(state, total, cached, settings):
    """按相邻普通请求分开计算两类异常。首条零命中不参与连续计数。"""
    category = state.pop("next", "普通请求" if "rate" in state else "首次观察")
    previous = state.get("rate")
    zeros = state.pop("zeros", 0)
    misses = state.pop("misses", 0)
    # 缺失缓存统计时无法判断是否命中，不计入连续次数。
    if not total or cached is None:
        state["rate"] = None
        return
    state["rate"] = cached / total
    if cached == 0:
        if not settings["zero_enabled"] or category != "普通请求" or total < settings["zero_notice_tokens"]:
            return
        # 第二次的上次命中率已经为零，连续判定独立于高命中条件。
        streak = state["zeros"] = zeros + 1
        if streak == 1 and (previous is None or previous < settings["high_hit_percent"] / 100):
            return
        severe = total >= settings["zero_popup_tokens"]
    else:
        if not settings["uncached_enabled"] or total - cached < settings["uncached_notice_tokens"]:
            return
        streak = state["misses"] = misses + 1
        severe = total - cached >= settings["uncached_popup_tokens"]
    # 持续异常仍逐次记数，超过最后一个提醒节点后静默，直到恢复。
    if streak not in settings["remind_at"]:
        return
    popup = settings["popups"] and (severe or streak >= settings["popup_from"])
    return previous, category, streak, "alert" if popup else "notice"


def handle(event, home, settings):
    """压缩用量单列。仅在压缩完成后重置普通请求的比较基线。"""
    session = event.get("session_id")
    if not session:
        return
    path = home / "uncached-alert" / (session.replace("/", "_") + ".json")
    hook = event.get("hook_event_name")
    state = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    # 旧版只保存整数连续次数，没有可用于比较的命中率。
    if isinstance(state, int):
        state = {}
    alert = None
    if hook == "PostCompact":
        state = {"next": "压缩后首条", "last_compaction": state.get("last_compaction")}
    elif hook == "PostModelRequest" and event.get("status") == "completed":
        usage = event.get("token_usage") or {}
        total = usage.get("input_tokens")
        cached = usage.get("cached_input_tokens")
        kind = event.get("kind")
        if kind in ("foreground_compaction", "background_compaction"):
            state["last_compaction"] = {
                "kind": kind, "input_tokens": total, "cached_input_tokens": cached,
                "output_tokens": usage.get("output_tokens"),
            }
        elif kind == "sampling":
            alert = evaluate(state, total, cached, settings)
        else:
            return
    else:
        return

    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    path.chmod(0o600)
    if alert:
        notify(home, session, total, cached, *alert, settings)


if __name__ == "__main__" and sys.platform == "darwin":
    # 旧版独立注册命令仍可执行。新安装由生成的入口统一调度。
    from provider_scope import applies
    from register_hooks import DEFAULTS
    event = json.load(sys.stdin)
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    if applies(event, home):
        handle(event, home, DEFAULTS["cache"])
