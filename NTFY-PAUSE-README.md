# 双信息员 ntfy 使用说明

## 初次配置（只需一次）

1. 保持原来的 NTFY_TOPIC、NTFY_TOKEN 不变，原主题为国外信息员。
2. 在 ntfy 手机应用中订阅一个新的、不易猜测的随机主题，显示名称设为「国内信息员」。使用与原主题相同的服务器。
3. 在 GitHub 仓库 Settings → Secrets and variables → Actions → New repository secret 添加 NTFY_DOMESTIC_TOPIC，值为新主题的实际名称（不是显示名称）。如果新主题需要认证，可添加 NTFY_DOMESTIC_TOKEN；公开主题通常不需要令牌。
4. 在本地终端运行 `python -c "import secrets; print(secrets.token_hex(32))"` 生成独立随机密钥，并将输出仅保存为 GitHub repository secret NTFY_DIGEST_KEY。不要提交到公开仓库或发送到聊天。若旧加密队列已经使用 NTFY_TOKEN 加密，必须先迁移或恢复发送，不能直接替换密钥。
5. 两个主题必须不同。打开 Actions → Get Hot News → Run workflow，分支 master，digest_action=run，digest_target=both，建立加密队列。国外频道无需配置密钥或恢复操作，始终按平台汇总发送。等待绿色完成并核对手机端。

## 分类规则

- 国内：今日头条、百度热搜、华尔街见闻、澎湃新闻、bilibili 热搜、财联社、凤凰网、贴吧、微博、抖音、知乎以及阮一峰。
- 国外：OpenAI、ChatGPT、Claude、Anthropic、Google AI、Hugging Face、DeepSeek、Qwen、Kimi、GLM、MiniMax、Qoder、OpenCode、奥特曼、Tibo、Hacker News、arXiv、机器之心、量子位、新智元。
- 新增 RSS 默认归入国外；如需归入国内，把该订阅在 config/config.yaml 中的 name 字段添加到 config/ntfy_agents.yaml 的 domestic_rss_names。现有热榜全部归国内；联网搜索默认归国外，可按来源名配置国内。
- 国外 AI 厂商、负责人、AI 媒体绕过关键词筛选；arXiv 与 Hacker News 仍按关键词过滤。RSS 新鲜度限制保留。混合 AI 分析不发送到任一 ntfy 主题，防止交叉泄露；网页和其他通知渠道保持原逻辑。
- 已去掉误命名为 Bing 新闻的重复 OpenAI RSS，它与保留的 OpenAI 订阅链接完全相同。

## 暂停和恢复

在 Actions → Get Hot News → Run workflow 里选择：

- digest_action: run（正常运行，保留暂停状态）、pause（暂停）、resume（恢复）。
- digest_target: domestic（仅国内）、foreign（仅国外）、both（两个一起）。
- 后台暂停和恢复仅对国内频道有效。国外频道正常发送，同一来源尽可能一条，超过 3800 字节才分批；手机静音不会使后台跨小时重新合并。
- ntfy 手机端静音不会通知 GitHub，不能代替上述操作。
- 国外频道已取消后台暂停；无密钥也直接按来源汇总发送。无密钥时不保证跨次去重或补发失败消息；配置密钥后仍可选用原有持久化去重和失败重试。国内暂存与暂停保持原逻辑。缺少国内主题时国内消息不会转发到国外；如已启用加密则会暂存国内消息，否则不会保存。
- 暂停期间仅保证归集实际抓取且通过筛选的资讯，不能补抓源站遗漏的内容。首次运行前没有去重基线，已有的新鲜条目可能首次进入队列。国外频道按平台汇总本次资讯；如启用持久化，则近期已见来源+链接保留30天并过滤已见条目。无密钥时仅本次去重，跨次可能重复。国内模式仍沿用原逻辑。
- 未发送成功的汇总保留在队列后续重试；遇到网络确认丢失、工作流取消、写回失败时可能重复。超长的单个 URL 保留待处理。
- 密文保存在 ntfy-digest-state 分支，不要删除或随意更换密钥。保留七天 Check In 机制。两个信息员共用 ntfy 服务限额，GitHub 调度可能延迟。

## 测试

`python -m unittest discover -s tests -p 'test_ntfy_*.py' -v`

自动测试模拟通知，不调用真实 ntfy。上线后需要配置 secrets 并进行手机接收验证。
