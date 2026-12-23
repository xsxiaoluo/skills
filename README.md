# Skills

面向 AI 编程助手的实用技能集。每个技能保存在独立目录中，可以单独安装和使用。

## [token-optimization](skills/token-optimization/SKILL.md)

在保留任务验收标准的前提下，找出最值得减少的 Token 消耗。默认从已有证据开始，给出一项可验证的调整。需要对账时，再按请求核对输入、缓存和计费档位。

### 安装

使用 [Skills CLI](https://github.com/vercel-labs/skills) 选择目标客户端和安装范围。

```sh
npx skills add xsxiaoluo/skills --skill token-optimization
```

也可以将 [skills/token-optimization](skills/token-optimization) 整个目录放入客户端的技能目录，保留其中的相对路径。

### 使用示例

> 用 $token-optimization 看看这次构建排查有没有重复读取日志。保留失败用例和错误位置，只给最值得先试的一项调整。

> 用 $token-optimization 对比同一对话中两笔费用相差很大的请求，区分缓存未命中、输入变长和计费升档，标明哪些原因还缺证据。

- [离线分析](skills/token-optimization/references/deep-audit.md#离线分析)使用 Python 3.11+ 标准库处理脱敏 JSON，可定位历史输入复用缺口、比较中转站实付与模拟费用、估算提前压缩是否划算。
- [历史用量与缓存分析](skills/token-optimization/references/deep-audit.md)涵盖 Codex、Claude Code 和 CC Switch 的统计口径与去重方法。
- [优化方法](skills/token-optimization/references/optimization-playbook.md)介绍如何减少工具返回、评估压缩阈值并保留交接信息。
- [两种可选的 Codex 提醒](skills/token-optimization/references/uncached-alert.md)可以独立启用。上下文提醒在轮次结束时提示压缩门槛的 60%、75%、85%。macOS 缓存告警区分普通请求、首次请求及压缩相关用量，对突然零命中或高额未缓存输入分级通知。安装技能不会启用提醒。

> 用 $token-optimization 核对这台机器的实际配置和模型收费档位，告诉我当前压缩门槛、建议值和依据。只预览上下文提醒，不改配置。

诊断时无需提供密钥、完整配置或整份会话记录。分享样本前请去除个人信息和敏感内容。
