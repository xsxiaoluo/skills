"""可选的 macOS Codex 高额未缓存输入提醒。仅处理已注册的 Hook 事件。"""

import json
import os
from pathlib import Path
import subprocess
import sys

NOTICE = 100_000
ALERT = 200_000

# 标题和内容作为普通参数传入，不将对话名拼进 AppleScript。
SCRIPT = """
on run argv
    set heading to item 1 of argv
    set detailText to item 2 of argv
    if item 3 of argv is "alert" then
        display alert heading message detailText as critical buttons {"知道了"} default button 1 giving up after 30
    else
        display notification detailText with title heading
    end if
end run
"""


def notify(home, session, total, cached, streak):
    """每个异常请求只发送最高级别的提醒，不等待弹窗关闭。"""
    name = ""
    index = home / "session_index.jsonl"
    if index.is_file():
        with index.open(encoding="utf-8") as lines:
            for line in lines:
                if session in line:
                    item = json.loads(line)
                    if item.get("id") == session:
                        name = " ".join((item.get("thread_name") or "").split())[:40]

    missed = total - cached
    if streak >= 2:
        heading = f"Codex 连续 {streak} 次高额未缓存输入"
        advice = "建议手动停止，整理交接摘要后再开新对话。"
    elif missed >= ALERT:
        heading = "Codex 未缓存输入过高"
        advice = "请检查此对话，必要时手动停止并交接。"
    else:
        heading = "Codex 未缓存输入提醒"
        advice = "请关注下一次请求的缓存命中率。"
    detail = (
        f"{name or 'Codex 对话'} [{session[-8:]}]\n"
        f"总输入 {total:,}，命中率 {cached / total:.1%}，未缓存 {missed:,}。\n{advice}"
    )
    mode = "alert" if streak >= 2 or missed >= ALERT else "notice"
    subprocess.Popen(
        ["/usr/bin/osascript", "-e", SCRIPT, heading, detail, mode],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def handle(event, home):
    """按会话记录连续异常次数。压缩完成或输入恢复后结束这一轮计数。"""
    session = event.get("session_id")
    if not session:
        return
    path = home / "uncached-alert" / (session.replace("/", "_") + ".json")
    hook = event.get("hook_event_name")
    if hook == "PostCompact":
        if path.exists():
            path.write_text("0", encoding="utf-8")
        return
    if hook != "PostModelRequest" or event.get("status") != "completed":
        return

    # 缺失缓存统计时无法判断是否命中，不计入连续次数。
    usage = event.get("token_usage") or {}
    total = usage.get("input_tokens")
    cached = usage.get("cached_input_tokens")
    if total is None or cached is None:
        return
    previous = int(path.read_text(encoding="utf-8")) if path.exists() else 0
    if total - cached < NOTICE:
        if previous:
            path.write_text("0", encoding="utf-8")
        return

    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.write_text(str(previous + 1), encoding="utf-8")
    notify(home, session, total, cached, previous + 1)


if __name__ == "__main__" and sys.platform == "darwin":
    handle(json.load(sys.stdin), Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex"))
