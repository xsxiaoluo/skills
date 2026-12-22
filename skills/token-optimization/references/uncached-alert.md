# 可选的 Codex 提醒

安装 Skill 不会注册 Hook。先确认用户想启用哪一种。已有同类实现（包括合并式交接脚本）时保留原配置，避免重复。以下脚本只在本机处理，不联网、不自动停止、压缩或新开对话。

## 上下文百分比提醒 · context

[上下文脚本](../scripts/context_reminder.py)在 `PostModelRequest` 记录最近一次普通请求的总输入。`Stop` 在同一轮结束时用 `systemMessage` 提示所占比例及具体门槛。分母为当前配置的自动压缩门槛，与账号额度、计费线分开。60% 提醒考虑阶段边界，75% 建议阶段收尾交接，85% 建议交接后再开始长阶段。跨档只报最高档，每档一次。`PostCompact` 后重新计数。

先按[推算压缩门槛](optimization-playbook.md#推算压缩门槛)告知用户建议值。脚本动态读取 `config.toml` 顶层及所选默认 profile 的 `model_auto_compact_token_limit`。仅支持显式正数和 `total` 口径。未设置或按前缀后增量计数时静默。项目、命令行或运行中会话可能覆盖配置，先核对实际生效值，存在差异时不要将这个估算当作实时进度。

## 缓存告警 · cache

[告警脚本](../scripts/uncached_alert.py)按会话计算。只在 macOS 使用系统通知和非阻塞弹窗。以下策略可调整脚本顶部常量。

| 已完成的请求 | 通知 | 弹窗 |
|---|---|---|
| 普通请求从上次命中率 ≥90% 突降至零 | 总输入 ≥50,000 | 总输入 ≥100,000 |
| 连续普通零命中，每次输入 ≥50,000 | 首次按上一行判断 | 第二次起，即使上次也为零 |
| 缓存读取大于零 | 未缓存输入 ≥100,000 | 单次 ≥200,000 或连续两次及以上 ≥100,000 |

同一请求只发最高档。两类连续次数分开，正常恢复就清零。首条和压缩后首条若为零命中，静默且不计次。中途安装无法还原前序状态，首次观察也按首条处理。缺少缓存统计不当作零，打断连续计数。失败或取消不参与统计。上次命中率和本次请求类型随提醒显示。

依据 [Codex 请求事件源码](https://github.com/openai/codex/blob/rust-v0.179.0/codex-rs/hooks/src/events/model_request.rs) 的 `kind` 区分 `sampling`、`foreground_compaction` 和 `background_compaction`。压缩请求只记最近一次类型和用量到 `last_compaction`，不弹窗、不混入普通计数。仅在 `PostCompact` 到达后重置基线。历史对账可用 `compaction_response_id`，弹窗前不依赖它。缺少或无法识别 `kind` 时两个脚本都跳过本次请求。

## 安装与核验

1. 核实 [Codex Hook](https://developers.openai.com/codex/hooks/) 版本和事件字段、实际 `CODEX_HOME`（未设时为 `~/.codex`）、现有 `hooks.json`、内联与项目 Hook。确认已有提醒覆盖范围。以下命令面向 macOS 或 Linux 的 POSIX shell，使用稳定的 Python 3.11+ 和已安装的技能目录。缓存告警仅限 macOS。
2. 在技能目录运行[注册工具](../scripts/register_hooks.py)预览。`context` 或 `cache` 可以单独指定。只列出要新增的命令，脚本留在原目录，移动或更新后重新核对路径与信任。

```sh
python3 scripts/register_hooks.py context cache
```

3. 用户明确要求启用所选项后，才对相同命令追加 `--apply`。仅追加到用户级 `hooks.json`，相同命令不重复添加。不同安装路径、其他脚本和内联配置需人工辨认。两项都用 `PostModelRequest`、`PostCompact`，仅上下文提醒用 `Stop`。由用户在 Codex 审核信任，不写入信任记录。
4. 用临时 `CODEX_HOME` 和模拟通知回放事件。验证首条静默、压缩后重置、连续零命中、恢复、跨档去重及会话隔离。再查 `hooks/list` 和实际触发记录，分别报告注册、信任、执行、显示。无需发大额测试请求。停用时仅移除本次新增的处理器。

两种状态分别保存在 Codex 主目录的 `context-reminder/` 和 `uncached-alert/`。通知会读取本机会话索引，显示对话标题、会话 ID 末尾及用量，留意共享屏幕和锁屏预览。
