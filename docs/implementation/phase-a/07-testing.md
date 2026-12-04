# 07 测试与自测清单

## 自动化分层与 fixture

1. 原有 unittest 全量，A01 记录真实基线；保留测试，失败逐条分类。
2. 新纯函数单测：canonical hash/非法 JSON/状态表/eligibility/配置来源/模型观察/投影/错误码。建议 tests/unit/test_events.py、test_state.py、test_eligibility.py、test_catalog.py、test_projection.py、test_auth.py。
3. 集成：沿用 tests/integration/test_runner.py、tests/fixtures/fake-cli/fake_agent.py、fake_cli.py；扩展四槽独立工作区、sleep/nonzero/invalid/waiting/large、单路 cancel/replay、冻结/reveal、无 Web。设置临时 root/HOME，清理环境变量，超时测试不依赖固定 sleep 成功；使用明确 ready 信号、有限等待。
4. 故障注入：在 artifact 发布、append 前后、fsync 前后、注册前后、external intent/result、投影事务、删除 tombstone 后、重建中间插入 failpoint（测试专用，生产不开放）；kill 子进程，校验原链、无重复启动、未知状态。不伪造磁盘故障结果，无法可靠模拟标限制。
5. 安全：tests/security/ 路径遍历、symlink/junction、超限、恶意 JSON/HTML、候选身份泄漏、错误消息、CSRF/Origin/Host、code replay、实例 Cookie、提前 reveal/篡改。不要访问真实秘密，使用合成 canary，扫描 HTTP JSON/SSE/DOM/导出错误。
6. 前端：mock contract + 实际本地 service；UI 三页、空/错/加载、冻结、断线、键盘；新 npm scripts lint/typecheck/test/build，按授权选测试工具，真实浏览器 smoke 不等同于组件快照。
7. 实机：Mac 与 Windows 合成 Document/Build、四 CLI 尽量按用户现有配置；真实 CLI 需要显式授权及可用额度，禁止绕过限流或修改模型配置。记录真实被测组合与不可用项，未覆盖组合标受限。Tier1 不测试并虚称防恶意同账号隔离。

测试数据：已有 sample-documents/{contract.md,ledger.csv,payments.csv,expected-baseline.md} 与 sample-documents-task.md；sample-git-repo/{invoice.py,tests/test_invoice.py,acceptance/check.py,TASK.md}；复制到临时目录，不改 oracle。新增测试使用合成小文件、空/大/中文路径、模拟 config、无真实账号。构造稳定 fixture hash/seed，独立评审者可重跑。测试配置不要包含真实模型 ID/凭据。

## 运行指令

现有：PYTHONPATH=scripts python3 -m unittest discover -s tests -t . -v；Windows $env:PYTHONPATH="scripts"; python -m unittest discover -s tests -t . -v。python -m compileall -q scripts tests；git diff --check。新用例保持同一 discover；pytest/ruff 不视为现有依赖。前端脚本拟在 A05 落地，npm ci / npm run lint / npm run typecheck / npm run test / npm run build，安装须授权。

现无 .github/workflows。A06 建议增加最小 CI（如获得 workflow 写权限），macos/windows 矩阵固定已验证 Python 版本、unittest+compileall+diff check；Web job 使用锁文件与 build/test，无凭据、无真实 CLI、无联网模型调用、无部署。CI 权限不足则交付本地同等命令与待补记录，不声称 CI 成功。失败先检查 job、具体测试、exit code，复现对应环境；不可删除 flaky test 来“通过”；可收敛时序、增加有限 wait，记录根因。

## 手工验收剧本（A06）

- [ ] 按 04 在 clean worktree 检查依赖、运行全量测试及构建。
- [ ] 用 fake CLI 四槽任务，从 CLI 创建，打开浏览器任务页；独立启动 Web 创建第二个任务，核实同一 Core。
- [ ] 阻断 D（FAKE_MODE/定向 fixture），取消或重跑 D，A/B/C hash 不变；关闭浏览器、重开，SSE 断线恢复。
- [ ] 比较匿名候选、验证原有文本/Diff、检查浏览器网络响应及错误中无身份；提前揭盲拒绝，真实合法 freeze/reveal 后展示身份。
- [ ] 进历史页，新/旧标识正确；旧只读；删除索引按 doctor 重建，比较语义与权威文件 hash。
- [ ] 跨页 Cookie、不同实例、code 过期/重放、CSRF、路径越界负例；浏览器日志不含 token/真实路径。
- [ ] Mac 与 Windows 分别使用合成 Document/Build 真 CLI 流程；记录版本、模型证据、真实测试退出码、quorum、PID cleanup、受限项。
- [ ] 升级/回滚：备份权威日志、关闭服务和活动任务，验证旧版不会误写新协议，恢复新版本可重建索引。
- [ ] 逐项填 02 的 T00–T32；Gate A 无 P0/P1、独立 reviewer 签署结论。

## 证据模板

```text
test_id: Txx
commit: <sha>
platform: <os/version/arch>
command: <redacted command>
fixture_hash: <sha256>
exit_code: <actual>
observed: <actual result and limitation>
evidence: <relative path/hash; private original retained locally>
status: PASS | FAIL | BLOCKED | NOT_APPLICABLE
reviewer: <role, independent context provenance>
```
预审的计划不是测试证据，历史报告不是当前测试，fake CLI 不是实际 CLI；没有环境就 BLOCKED。所有失败样本保留。收集测试摘要及证据 hash，不上传私有 stdout/manifest/实际配置。
