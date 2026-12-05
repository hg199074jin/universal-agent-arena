# Phase R follow-up 执行进度

- 日期：2026-12-05
- 仓库：`hg199074jin/universal-agent-arena`
- 分支：`feat/arena-v3-program`（未合并 main）
- 工作区：`/Volumes/ORICO/Projects/universal-agent-arena-v3-program`
- 外部复审基准：`b70b215eab66e50140424a7c3b83b774cfface12`（运行代码 `5b570b7`）
- 交接包：`b78a032`（09–12 技术负责人自审与竖切片契约）
- 旧自报 CODE PASS 已被外部复审重新打开；本台账只记录本次实际执行结果，不改写旧报告。

## 竖切片状态

| 切片 | 范围 | 代码提交 | 状态 | 实际验收 |
| --- | --- | --- | --- | --- |
| V0 | 基线/RED/证据台账 | `b78a032` | DONE | 原套件 745 tests / 2 skip；compileall/node --check/git diff --check；`proof-ledger.json`、`red-green.md` |
| V1 | 跨进程预算/CAS/external intent（S10–S12） | `1776a61` `3aa015f` `d1965a5` | DONE | 两独立 OS 进程争最后额度恰一赢家；同版本 CAS 至多一次；intent 先于调用；未知不重发；S12 测试 `test_two_os_processes_same_version_append_at_most_once` 等 |
| V2 | 真实 OpenAI/Anthropic 协议、tool loop、usage/intent（S04–S06） | `fdb9462` | DONE | 真实 loopback server 捕获 message array、x-api-key/anthropic-version、body usage、tool 二轮请求、截断/401/429/非法 JSON fail-closed |
| V3 | 内容基线 v2 + 真实 Standard review（S01–S03） | `d8431d8` | DONE | 基线从冻结输入派生 5000/165/真实 refs；review 请求含 rubric/claim 级支持；无评估器不 freeze；789 tests |
| V4 | ClaimSnapshot v1→v2 + 合法评分 + 证据仲裁（S07–S09） | `755d56e` | DONE | V1 X 撤回、V2 新增 O2/O3；judge 请求消费 V2；评分全维度/NaN/bool 拒绝；Chief 证据仲裁；809 tests |
| V5 | scoped 授权 + Build winner binding（S13–S14） | `b2a6cf4` | DONE | 只读 scoped grant；跨 run 隔离；freeze 产出真实 non-empty winner-binding；Web plan 读取；真实 Build apply/verify；871 tests |
| V6 | trial/cohort 完成度、画像、统一导出（S15–S17） | `fb1ea6b` `fdfd08a` `28f217d` | DONE | 部分核对→pending、全漏→recall 0；production/track 互斥分母；profiles/leaderboard/trends 来自落盘事实；CLI/Web/export 同口径；914 tests |
| V7 | 三臂比较（S18–S19） | `a835188` | DONE | 真实 V1 CLI（完整 SHA `2a441d38…`）独立 worktree；固定 clean 树；原生 start/wait/freeze/reveal；A/B/C 可复算；缺 V1 时 BLOCKED_EXTERNAL；924 tests |
| V8 | Pack 两阶段导入/原子发布（S20–S21） | `f996873` | DONE | preview→confirm→atomic import；版本不可变；恶意路径/hash/半成品拒绝；plan/manifest/workspace pack hash 一致；959 tests |
| V9 | ClaimSnapshot 证据工作台 + READY 交付/导出（S22–S23） | `d120d81` | DONE | 实际点击 P001/P002/L1–L4/反证/改判 v2；READY/SUPERSEDED/TAMPERED；真实 docx/xlsx/文本 PDF；认证下载哈希校验；979 tests |
| V10 | Agent 生效视图 + 仓库内七页浏览器验收（S24–S25） | `63fd8d9` | DONE | requested/configured/observed 分离；七页真实 Chromium 操作；真实下载解析；SSE/权限/跨实例/375px；浏览器 exit 0；983 tests |
| V11 | 合成全链、Office/长文、最终回归与独立终审（S26–S28） | `5708fa4` | DONE（Gate R CODE PASS） | 生产 runner→Standard/Deep 真实 local server→V2→READY→浏览器导出；S27 Office/PDF 实际渲染；最终 1002 tests / 1 skip；reviewer Round 3 PASS（0 P0/P1） |

## 关键修复（本轮新增）

- **终审 P1（a9630e1 → 27979ae）**：生产 evaluator 接入四个只读证据工具
  （run_id/路径/Shell/越界/字节上限）；HTTP 3xx 一律拒绝；worker 在 Popen 前
  reserve CLI+logical 并写 durable intent，超 cap 不启动；decision/delivery
  版本分配进入 companion stream lock；OOXML 固定 ZIP 时间戳。
- **终审 P2 加固（27979ae → 5708fa4）**：缺 sha256 的冻结文件拒绝读取；git
  locator 只允许本 run source_head/冻结 anchor commit；lock 父目录 0700；
  heartbeat 启动纳入 try/finally。
- **生产 Deep 外部调用缺 intent（F-R05a 延伸）**：runner 的 Deep 分支原调用
  `resolve_judge_evaluator(..., 无 run/ledger)`，8 个真实 Deep HTTP 请求没有
  `EXTERNAL_INTENT`，且 Deep 编排器已记账，直接复用 ledger 会重复计费。现
  `charge_budget=False`：仍先写 durable intent（API 计数），预算只由编排器
  记一次 logical；S26 断言 worker+Standard+8 Deep 共 10 个 intent、9 个 HTTP
  request hash 全部命中。
- **Standard evaluator 来源误标**：runner 把已解析的 `http_api` evaluator 传入
  `run_review` 时，原逻辑一律标 `injected`。现由生产入口显式传
  `evaluator_source="http_api"`；测试注入仍默认 `injected`。
- **S26 改为生产链**：不再手工调用 `run_deep_review`；真实 runner 在
  `strategy=review, review_depth=Deep` 下完成 Standard/Deep，测试只做冻结/裁定/
  交付/评分/三臂/浏览器。
- **S26 浏览器同 run 验收**：交付页加载同一 run，预览 5000/165/C04、READY 清单、
  通过 Web 导出 PDF 并下载，解析字节内容；不再只引用 V10 的另一条浏览器链。

## 最终验证

- 全量命令：`PYTHONPATH=scripts python3 -m unittest discover -s tests -t .`
- 结果：见 [final-report.md](final-report.md)「最终验证」；本文件不预先写 PASS。
- 静态检查：`python3 -m compileall -q scripts tests`、`node --check
  scripts/arena/web/static/app.js`、`node --check tests/browser/run_workbench.mjs`、
  `node --check tests/browser/s26_view.mjs`、`git diff --check`。
- 独立终审：最终代码 SHA 冻结后由新上下文 `magpie-reviewer` 复核；结论见
  [review.md](review.md)。

## 外部阻断（不转化为内部完成）

- 真实模型/HTTP Probe：`ARENA_CONFIG` 未设置、`config/agents.local.json` 不存在，
  无明确授权的 endpoint/model/额度；BLOCKED_EXTERNAL，见 [unresolved.md](unresolved.md)。
- Windows V3 真机：本机 Darwin，无 Windows 主机；BLOCKED_EXTERNAL。
- 人工核对：无人工操作员；golden 第二步仍按 TTY/人工门禁，不被自动化替代。
- 真实企业资料：按红线未使用；全部为合成材料。
