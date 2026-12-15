# ntfy 暂停与恢复汇总

## 使用方法

1. GitHub → Actions → Get Hot News → Run workflow（分支 master）。
2. 第一次先选 run，等待绿色完成，建立已有新闻链接基线。
3. 想暂停时，选择 digest_action = pause 并运行。等待绿色完成后，后续定时任务照常采集，ntfy 不发送。
4. 想恢复时，选择 digest_action = resume 并运行。程序会先采集一次，再把积累的消息按来源发送，每个来源尽量一条，不超过 3800 UTF-8 字节；过长按完整链接分批。
5. 平时无需手动操作，原有每小时调度保持不变。不要用 ntfy 手机端静音按钮代替这里的控制，它不会通知 GitHub。
6. 如果恢复失败，检查 Send pending ntfy digest 与 Save encrypted ntfy queue 步骤，剩余未确认发送的项目会在后续运行重试；网络确认丢失、任务取消等情况下仍可能重复。

## 存储与配置

- 单个 ntfy 主题受支持，沿用现有 NTFY_TOPIC、NTFY_SERVER_URL、NTFY_TOKEN secrets。
- 推荐设置独立的高强度随机 NTFY_DIGEST_KEY（32 字节随机值，例如在本地终端用 `python -c "import secrets; print(secrets.token_hex(32))"` 生成），仅保存到 GitHub Actions Secrets，不能写到公开仓库或日志。没有独立密钥时使用现有 NTFY_TOKEN；两者都没有时普通推送保持原样，暂停/恢复拒绝运行。启用后不要随意更换或删除密钥，否则历史队列不可解密。
- 队列使用 Fernet 认证加密，密文存放在独立 ntfy-digest-state 分支的 ntfy-digest-state.enc 文件；不要删除此分支。Check In 删除历史运行记录时不会删除这个分支。公开仓库的旧密文仍会留在 Git 历史中，故请保护密钥。
- 暂存的是原配置正常会发送的报告条目（保留原有关键词/AI/区域筛选），按来源及链接去重。首次运行之前的条目可能缺少历史基线；准确范围是暂停期间实际采集到、且近期没有观察到的条目，不保证补抓未被 RSS/热榜提供的所有文章。
- 暂停只影响 ntfy，不影响其他通知渠道、采集、AI 翻译或现有网页报告。
- 定时任务可能延迟，请等待上次手动操作完成后再切换状态。保留原项目七天签到机制。长时间积压仍受 GitHub 文件大小、工作流运行时间和 ntfy 额度限制。若单条 URL 自身超过限制，保留待处理，不丢弃。
- 若要回滚，先恢复发送清空队列，再回退功能提交；不要直接删除队列。

## 测试

`python -m unittest discover -s tests -p test_ntfy_pause_digest.py -v`

测试不调用真实 ntfy 接口。真实手机接收、GitHub Secrets 与队列写入需要上线后执行一次 run → pause → resume 确认。
