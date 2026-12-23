"""仅为可确认的非 OpenAI 官方登录供应商启用提醒。"""

import json
from pathlib import Path
import tomllib
from urllib.parse import urlsplit


def applies(event, home):
    """逐次核对会话来源，配置切换或来源不明时不触发，不读取认证文件。"""
    transcript = event.get("transcript_path")
    session = event.get("session_id")
    if not transcript or not session:
        return False
    try:
        with (home / "config.toml").open("rb") as source:
            config = tomllib.load(source)
        profile = config.get("profiles", {}).get(config.get("profile"), {})
        provider = profile.get("model_provider", config.get("model_provider", "openai"))
        if not provider or provider.lower() == "openai":
            return False
        definition = config.get("model_providers", {}).get(provider)
        if definition is None or definition.get("requires_openai_auth", False) is not False:
            return False
        host = (urlsplit(definition.get("base_url", "")).hostname or "").rstrip(".")
        if host.endswith((".openai.com", ".chatgpt.com")) or host in ("openai.com", "chatgpt.com"):
            return False
        # 当前 Codex 的请求事件提供会话文件路径，供应商在首行元数据中。
        with Path(transcript).open(encoding="utf-8") as source:
            record = json.loads(source.readline())
    except (OSError, ValueError):
        return False
    meta = record.get("payload") or {}
    return (record.get("type") == "session_meta"
            and session in (meta.get("session_id"), meta.get("id"))
            and meta.get("model_provider") == provider)
