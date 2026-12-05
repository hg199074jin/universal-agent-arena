# Phase R follow-up 未决项与外部阻断

本文件只列**真实未完成**或**外部条件阻断**；内部功能缺口不在此豁免。最终状态
随 [review.md](review.md) / [final-report.md](final-report.md) 更新。

## 1. 外部阻断（BLOCKED_EXTERNAL）

| 项 | 当前事实（2026-12-05） | 已就绪的可执行入口 | 影响 |
| --- | --- | --- | --- |
| 真实 HTTP/模型 Probe（S27） | `ARENA_CONFIG` 未设置；`config/agents.local.json` 不存在；无明确授权的 endpoint/model/额度。不能把 loopback 协议替身当作真实模型，也不能自动调用付费/外部资源。 | `arena start ... --review-depth Deep`，在获得明确授权的配置/endpoint/env 后执行；本仓库的 `http_api` 只读 env 名，不硬编码模型。 | S01/S04–S09 的**真实模型**子项未执行；协议/安全/预算链已由 loopback server 和合成替身验证。 |
| Windows V3 真机（S27/S28） | 本机 `Darwin`，无 Windows 主机；无 Windows 真机/授权。POSIX 测试全部执行。 | 在 Windows 上以同一最终 SHA 运行 `python -m unittest discover -s tests -t .` + 七页浏览器 + 锁/ACL/进程树/恢复/安装回滚。 | Windows 专属项不能声称通过；Mac 项独立有效。 |
| 人工核对（S27） | 无人工操作员；golden 第二步要求 TTY/人类确认，不能由自动化替代。 | `arena golden propose` 后由人工执行 `golden approve --redaction-confirmed --authorization-ref ...`；命令已可用。 | 合成 oracle 评分与人工真值分离；不把测试替身当人工确认。 |
| 真实企业资料 | 按红线未使用；全部输入为合成。 | 用户提供已授权脱敏材料后可复用同一命令。 | 不证明真实企业数据上的模型质量/合规性。 |
| 真实多租户/生产 Web 部署 | 只验证 loopback + 一次性会话 + 隔离实例；未部署反向代理/多租户。 | `arena.py web --root ...`；生产化需另行授权。 | 不声称生产安全边界已验收。 |

## 2. 已知非阻断边界（如实登记，不冒充通过）

- **真实模型能力/质量**：S26 的 worker、challenger、correction、chief 是确定性
  test double（本地协议 server）；只证明软件链和业务语义。三臂的真实 V1 arm 是
  真实 V1 CLI，但 worker 结果仍为合成。
- **PDF 字体**：文本层 PDF 使用 Type0 STSong-Light + UniGB-UCS2-H + ToUnicode，
  `pdftotext` 可提取，但字体未嵌入；不做视觉/版式保真声明。Word/Excel 为最小
  有效 OOXML 包。
- **Office 真实应用**：本机以 Quick Look（docx/xlsx）和 pdftoppm（PDF）实际渲染，
  未运行 Microsoft Office 应用本身；`officecli` 结构校验 + pandoc/openpyxl/
  pdftotext 内容解析为独立证据。
- **浏览器二进制**：Playwright 1.65.1 为仓库隔离依赖，Chromium 为外部前置；
  本机实际执行 exit 0，未把“已安装浏览器”写成仓库内保证。
- **历史 V1 worktree**：S26 从本机 clone 的冻结 commit 创建 detached worktree；
  若该 commit 不在 clone 中，B 臂以 `BLOCKED_EXTERNAL` 记录（有可执行契约，不伪造）。
- **Tier2/实验 Fusion**：仍为可选未实现；不改变高风险 fail-closed。
- **Windows ACL 用例**：全量 suite 的 1 个 skip 是既有 Windows ACL 用例（非本机
  平台），原因随最终运行记录。
- **API cap 与工具续轮**：每请求（含工具续轮）都计 `api_requests`，其 cap 沿用
  logical `hard_cap`；工具密集的 Deep 计划可能在少量续轮后 fail-closed 为
  INCOMPLETE。这是 10 §2“现有独立 cap 不放宽”的保守实现，不是静默放行或省略
  门禁；需要工具密集计划时应显式提高已授权的计划/cap，而不是自动放宽。
- **测试 socket warning**：全量 suite 仍打印少量 `ResourceWarning: unclosed
  socket`（测试进程退出前），不影响结果；已登记为测试卫生项，不是生产连接泄漏。

## 3. 内部缺口

最终代码 `5708fa4` 的独立 Round 3 为 **PASS（0 P0/P1）**；Round 1 的五个 P1
已全部关闭，Round 2 的四个可修 P2 已关闭，剩余 P2-C/P2-D 已在本文件登记为
非阻断运行/测试卫生项。内部缺口当前为零；若后续再改运行代码，必须重新补审
差异并复跑，不得沿用本结论。

## 4. 需要用户执行的最小补验

1. 若要在真实模型上验收：提供**已明确授权**的 `http_api` endpoint/model/额度与
   脱敏合成资料，设置 `ARENA_CONFIG` 或 `config/agents.local.json`，按
   `docs/usage.md` 运行 `review_depth=Deep`；不要把密钥写入仓库。
2. 若要在 Windows 验收：在 Windows 真机同一最终 SHA 运行全量 suite、七页浏览器
   与安装/恢复负例，回报实际 exit code。
3. 若要人工真值：按 golden 两步门禁由人工确认，保留 authorization_ref 和
   oracle_reviewed_hash。
