# V11 / S26–S28 — 合成全链、Office/长文与最终验收

状态：**Gate R CODE PASS（内部工程标准，最终代码 SHA `5708fa4`；
[review.md](review.md) Round 3 PASS，0 P0/P1）。真实模型/Windows/人工项为
BLOCKED_EXTERNAL，整体 Gate R/F 仍 PARTIAL，不是 FULL PASS。**

## 1. 业务结果

| 项 | 实际结果 |
| --- | --- |
| S26 统一合成审计 | 生产 `runner` 以 `strategy=review, review_depth=Deep` 执行：fake audit worker（O1 + 错误 X）→ 真实 loopback HTTP server 上的 Standard `evidence_domain` → 两 challenger → correction（撤回 X，新增 O2=165、O3 资料限制）→ 4 judges → chief；V2 快照被后续 judge 请求实际消费 |
| S26 独立基线 | `review/baseline/baseline.json` 从冻结输入派生：O1 5000、C05 165、C04 unresolved；每条有真实 anchor/check |
| S26 三臂 | A（V3 direct）TP3/FP0/FN0；B 真实 V1 CLI（worktree `2a441d38…` clean）TP3/FP0/FN0；C（V3 hybrid 含 X）TP1/FP1/FN2；报告可复算，B 的 V1 身份由 full HEAD 证明 |
| S26 浏览器 | 同一 run 在真实交付页加载：预览 5000/165/C04、无 C02 错误；清单 READY；通过 Web 导出 PDF 并在 Chromium 下载；PDF 文本层解析 5000/165，页面无 JS error |
| S25/V11 七页复跑 | `browser-v11/run.log` 最终 `PASS`，run `20261205-102713-07c26c9f`；Word sha `a7be8c7d…`、PDF sha `8b3ac278…`；截图在 `browser-v11/`；V10 历史截图/日志保留 |
| S27 Office/长文 | 81 条中文长文档（含 60×长段落）由真实导出器生成 docx/xlsx/pdf；officecli 结构校验；pandoc/openpyxl/pdftotext 解析内容；pdfinfo 10 页；pdffonts STSong-Light/UniGB-UCS2-H 未嵌入；Quick Look 渲染 Word/Excel PNG；pdftoppm 渲染 PDF 前两页；OOXML 使用固定 ZIP 时间戳，同内容重复导出的 sha256 稳定 |
| S28 最终验收 | `5708fa4` 全量 1002 tests / 0 fail / 1 skip；compileall、node --check、git diff --check；F-R01–16、S01–28、原 R-T01–50 证据统一；reviewer Round 3 PASS（0 P0/P1），报告提交只改文档 |

## 2. S26 生产链与可证伪性

实际命令：

```sh
PYTHONPATH=scripts python3 -m unittest tests.e2e.test_s26_full_chain -v
```

测试不手工调用 `run_deep_review`，而是让 `start_run` 启动的真实 runner 走生产
Standard/Deep 分支。loopback server 捕获 9 个请求：

```
evidence_domain, challenger, challenger, correction, judge, judge, judge, judge, chief
```

每个请求都断言 `/v1/chat/completions`、真实 message array、Authorization 存在、
model 为配置的本地协议替身；`request_sha256` 必须命中事件流中先于请求的
`EXTERNAL_INTENT`。Deep 的 8 个 intent `reserved={}`（编排器已记账，不重复计费），
worker+Standard 的 2 个 intent 正常预留；共 10 intent / 10 settlement。

关键业务断言：

- V1 快照含 X；correction 请求的 `snapshot_sha256 == v1.snapshot_sha256`；
- V2 `previous_sha256 == v1.snapshot_sha256`，X `withdrawn`，O2 amount `165.00`；
- 4 个 judge 请求的 `snapshot_sha256 == v2.snapshot_sha256`，claims 含 O2 且
  accepted 集合不含 X；
- CLI `arena freeze` 后创建 accept/reject 决策；`build_delivery` 为 READY；
  正文含 5000/165、P001/P006，不含 X；review_log 保留被撤回行；
- 独立 Decimal：P001+P002−5000=5000；P006−5835=165；
- Word 导出解析 5000/165/C01；浏览器 Web 导出 PDF 下载字节解析 5000/165
  （最终全量 run 的 S26 浏览器 PDF sha256 `cdc9495ce7f1f8cc05f34fff13aef1f7584dc91a14f300638565ebdf4a040369`）；
- Oracle 评分 TP3/FP1/FN0、precision .75、recall 1.0；CLI `history` 复算一致；
- 三臂 A/B/C 报告独立落盘，B 为真实 V1 CLI。

**Falsifiability（本轮新增/复验）**

```
# K 去掉 Deep 的 durable intent（charge_budget=False 不写 intent）
FAIL S26 intent count / request_sha256 命中
# L judge 请求只带 hash 不带 V2 claims
FAIL S26 judge payload snapshot_sha256/claims 断言
# M 撤回的 X 重新进入正文
FAIL S26 body/no-X + 浏览器预览/PDF 断言
# N 基线只存 hash 不存业务事实
FAIL S26 baseline 5000/165/refs/checks 断言
```

## 3. S27 Office/长文实际证据

命令：

```sh
PYTHONPATH=scripts python3 -m unittest tests.e2e.test_s27_office_bundle -v
```

产物（`office-v11/`，sha256）：

| 文件 | sha256 |
| --- | --- |
| `s27-long.docx` | `c1d84c26ab8c264ee8b8cb5174d2ec3c64006bbbd4c1e31fddf227bb4a735de9` |
| `s27-long.xlsx` | `832e5187204a1020ea2bab77b93440eec5f6b301227deabdd3f350ef5c2dfdd2` |
| `s27-long.pdf` | `8f6afc6ed86f20fa9eeaf119593ae5d71d927932f5e58b3fc03ec7a2bff6d373` |
| `word-preview.png` | `ee234dd136351c1de530e9f0f7427480eb8ba60ddf2bc965fcdaa30600f76336` |
| `excel-preview.png` | `dfa9d472d2ba05b4fe1387824c6c9a040843aa2c4cb37d7096b8de04911d9b5d` |
| `pdf-page-1.png` | `0335ff66b5912c54c682fe96dd7f1d726e284623c919c736660e9feca2ae6fa9` |
| `pdf-page-2.png` | `6345c4c057aeb07f299a37ea73fa8daeda115ccefa0cc10e120782f3102a8663` |

`render-status.json`：`word=quicklook_rendered`、`excel=quicklook_rendered`、
`pdf=pdftoppm_rendered`、`pdf_pages=10`、字体 `STSong-Light / UniGB-UCS2-H (not
embedded; text layer authoritative)`、`synthetic=true`。

边界：产物是真实 OOXML/PDF（不是伪扩展名），但 Word/Excel 为最小有效包；PDF 是
文本层 PDF，字体未嵌入，不做视觉/版式保真声明；真实 Office 应用（Microsoft Word/
Excel）渲染未执行，本机以 Quick Look 实际渲染为证据。

## 4. S28 最终验证

最终代码 SHA `5708fa4`：1002 tests / 0 fail / 1 skip（295.021s）；compileall/
node --check/git diff --check 通过；独立 reviewer Round 3 记 **PASS（0 P0/P1）**。
详见 [final-report.md](final-report.md) 和 [review.md](review.md)。报告提交只改
文档，`5708fa4` 后无运行代码改动。

## 5. 如实边界

- 合成 worker/协议 server 只证明执行、协议、证据、评分、交付链，不证明真实模型
  能力；真实模型 probe 为 BLOCKED_EXTERNAL。
- 浏览器同 run 验收使用真实 Chromium + 一次性会话，但数据是合成；真实多租户部署
  未验证。
- 三臂 B 的真实 V1 CLI 由本机 clone 的冻结 commit 创建 detached worktree 执行；
  若该 commit 不在 clone 中，B 会以 `BLOCKED_EXTERNAL` 记录而不是伪造。
- Windows V3 真机、人工核对、真实企业资料：未执行，分别 BLOCKED_EXTERNAL/按红线
  不使用；详见 [unresolved.md](unresolved.md)。
