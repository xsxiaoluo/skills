# 可选的 Codex 提醒

安装 Skill 不会注册 Hook。只查询时，分别核对本地 JSON、已生成的入口与 Codex 实际加载的命令。用户要求调整时，保留未提及的配置项。所有事件都在本机处理，提醒不自动停任务、压缩或开新对话。

## 本地配置与更新

先确认当前客户端、[事件字段](https://developers.openai.com/codex/hooks/)、实际 `CODEX_HOME`（未设时为 `~/.codex`）、用户和项目的文件与内联 Hook。使用稳定的 Python 3.11+，以下命令在 Skill 目录执行。缓存提醒只适用 macOS。

1. 首次配置用 `python3 scripts/register_hooks.py context cache --init`，只创建 `$CODEX_HOME/token-optimization-hooks.json`。按需只选 `context` 或 `cache`，省略两者时都关闭。已有文件直接编辑，不重新初始化。配置、生成物、状态与备份均留在本机。
2. 按用户选择修改 JSON。运行[注册工具](../scripts/register_hooks.py)预览，检查将创建或更新的文件、事件和已有同类命令。用户已授权启用或调整时再应用，用同一命令再次预览应无文件变化。

```sh
python3 scripts/register_hooks.py
python3 scripts/register_hooks.py --apply
```

3. **修改配置或升级 Skill 后需要重新应用。** 工具把配置写入本机 `context-handoff-hook.py`，把处理器复制到 `token_optimization_hooks/`。已生成的版本不依赖仓库路径。停用时将对应 `enabled` 设为 `false`，不带功能名重新应用。传入功能名会显式开启该项。两项都用 `PostModelRequest` 和 `PostCompact`，仅上下文提醒需要 `Stop`。
4. 首次迁移已有合并脚本，先比对功能、备份原件并确认已有升级授权。仅这一次在初始化、预览和应用时加 `--adopt`，允许替换旧入口，初始化时沿用原脚本按 90% 窗口估算的设置。工具复用现有合并命令，合并已选功能在同一 Skill 路径、同一解释器下的旧版独立注册。其他路径、项目级和内联脚本要单独辨认，发现重叠先解决归属。工具不写入信任记录，新增或变更命令由用户在 Codex 审核信任。

旧注册命令如果使用 Python 3.9 或 3.10，生成的入口会在读取事件前切换到执行 `--apply` 的本机 Python 3.11+。更换解释器后重新应用，勿跨机复制生成物。

## 供应商范围

上下文提醒和缓存告警仅对能确认的非 OpenAI 官方登录供应商生效，包括 Sub2API 等自定义中转。注册可以保持启用，官方会话不计次、不更新提醒状态、不通知、不弹窗。

[供应商判断](../scripts/provider_scope.py)逐次核对事件的 `transcript_path` 首行会话身份、`session_meta.model_provider` 和本机 `config.toml` 中默认 profile 或顶层供应商。默认 `openai`、要求 OpenAI 认证的供应商、OpenAI 或 ChatGPT 官方域名都跳过。会话和配置不符、未找到供应商定义、会话来源不明时也跳过。无需读取登录凭据。事件不直接提供逐请求登录方式，配置覆盖或对话中途换供应商可能导致漏报。

## 缓存告警 · cache

按 `session_id` 分开计次，统计单位是模型请求。一轮对话可能发出多次请求，其他会话的异常不会累加到本会话。

[告警脚本](../scripts/uncached_alert.py)按会话分别统计以下两类异常。未缓存输入等于总输入减去缓存读取。阈值都包含等号，单位为 token。每个提醒节点发一条 macOS 系统通知。需要弹窗时同时显示相同标题和正文，包含对话名、会话 ID 末尾、上次和本次命中率、总输入、未缓存输入及建议。弹窗独立运行，不阻塞 Hook。

| JSON 字段 | 初始设置与含义 |
|---|---|
| `enabled`、`zero_enabled`、`uncached_enabled` | 缓存总开关，及零命中、非零高额未缓存的分项开关。选装缓存时两项均开 |
| `high_hit_percent` | 前一次命中率达到 90% 时，首次突降为零可提醒 |
| `zero_notice_tokens`、`zero_popup_tokens` | 零命中按总输入，50,000 开始计次，100,000 达到单次弹窗档 |
| `uncached_notice_tokens`、`uncached_popup_tokens` | 缓存读取大于零时，按未缓存输入，100,000 开始计次，200,000 达到单次弹窗档 |
| `remind_at` | 默认 `[1, 2, 5]`，第 2 次提示检查，最后一个连续异常节点建议手动停止并交接。其他次数即使达到弹窗档也静默 |
| `popup_from` | 默认 2，从第二次起，命中提醒节点即升级为弹窗加通知 |
| `popups`、`popup_seconds` | 默认开，30 秒自动关闭。关闭弹窗仍保留系统通知 |

首次观察、压缩后首条若为零命中，静默且不计次。此前命中率低于高命中线时，普通零命中首次只计次，后续可独立触发。正常恢复、低于计次线或切换类别会结束原连续计数。缺少缓存统计打断计数，失败、取消不参与。比如上次命中 95%，随后连续 7 次零命中、每次输入 60,000，第 1 次通知，第 2、5 次通知加弹窗，恢复后重新计数。

依据 [Codex 请求事件源码](https://github.com/openai/codex/blob/rust-v0.179.0/codex-rs/hooks/src/events/model_request.rs)，仅已完成的 `sampling` 参与判断。`foreground_compaction` 和 `background_compaction` 只记最近一次压缩用量到 `last_compaction`，不提醒。仅在 `PostCompact` 后重置基线。历史对账可用 `compaction_response_id`，弹窗前不依赖它。缺失或未知的 `kind` 跳过。

## 上下文百分比提醒 · context

[上下文脚本](../scripts/context_reminder.py)由 `enabled` 控制。普通请求记录最近输入，`Stop` 在同一轮结束时用 `systemMessage` 提示。`bands_percent` 默认 `[60, 75, 85]`，依次提示阶段边界、收尾交接、交接后再开长阶段。跨档只报最高档，每档一次。`PostCompact` 后重置。迁移合并脚本时沿用当前周期已提醒的档位。

按[推算压缩门槛](optimization-playbook.md#推算压缩门槛)核对实际配置。动态读取 `config.toml` 顶层和默认 profile，仅支持 `total` 口径。`window_percent` 默认 0，仅用显式正数 `model_auto_compact_token_limit`，未设时静默。设为 90 时取配置窗口的 90%、显式压缩门槛、事件窗口中的最小正值。该选项只影响提醒估算，不修改模型窗口、自动压缩或计费规则。项目、命令行和运行中会话可能覆盖配置。

## 核验

在临时 `CODEX_HOME` 模拟通知，回放首条、压缩、连续 7 次异常、恢复、跨档、会话隔离和开关。再查 `hooks/list` 的命令、启用和信任，按会话核对 `context-reminder/` 与 `uncached-alert/` 的运行记录。区分注册、执行、系统通知实际显示。留意通知权限、专注模式和锁屏预览，无需发大额测试请求。
