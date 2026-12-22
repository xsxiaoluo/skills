"""预览或按用户选择追加 Codex 提醒。仅引用本目录脚本，不写信任或模型配置。"""

import argparse
import json
import os
from pathlib import Path
import shlex
import sys

HANDLERS = {
    "context": ("context_reminder.py", ("PostModelRequest", "PostCompact", "Stop")),
    "cache": ("uncached_alert.py", ("PostModelRequest", "PostCompact")),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("features", nargs="+", choices=HANDLERS)
    parser.add_argument("--apply", action="store_true", help="写入已预览的所选提醒")
    args = parser.parse_args()
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    path = home / "hooks.json"
    config = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    hooks = config.setdefault("hooks", {})
    added = []
    for feature in args.features:
        if feature == "cache" and sys.platform != "darwin":
            parser.error("缓存通知和弹窗需要 macOS")
        if feature == "context" and sys.version_info < (3, 11):
            parser.error("上下文提醒需要 Python 3.11 或更新版本")
        name, events = HANDLERS[feature]
        command = shlex.join([sys.executable, str(Path(__file__).resolve().with_name(name))])
        for event in events:
            groups = hooks.setdefault(event, [])
            # 只认相同命令。其他路径或自定义的合并 Hook 由安装前核对。
            if any(h.get("command") == command for g in groups for h in g["hooks"]):
                continue
            groups.append({"hooks": [{"type": "command", "command": command}]})
            added.append((event, command))

    print("写入" if args.apply else "预览", path, "新增处理器", len(added))
    for event, command in added:
        print(event, command)
    if args.apply and added:
        path.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
