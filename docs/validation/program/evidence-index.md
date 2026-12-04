# Evidence Index — Universal Agent Arena V1.5→V3.0 全周期

## 本轮真实证据（V3 worktree，`feat/arena-v3-program`）

| 证据 | 内容与出处 | 证据等级 |
|---|---|---|
| T00 基线复跑 | 2026-12-03，`PYTHONPATH=scripts python3 -m unittest discover -s tests -t .` → `Ran 126 tests in 36.159s / OK`（本机执行，darwin arm64） | 本轮实测 |
| V3 worktree/分支 | `/Volumes/ORICO/Projects/universal-agent-arena-v3-program`，branch `feat/arena-v3-program` 自 `2a441d3`；`a393ec9` cherry-pick 三项 Windows 修复；主工作区 main `fa0005d` 未改动 | git 事实 |
| 前置完整阅读 | 全周期 8 份文档、Phase A 11 份文档、V2–V3 架构规范 477 行、R01–R16 评审裁定、scripts/arena.py + scripts/arena/ 全部源码、tests/ 全部单元/集成测试、fixtures、Schema、配置样例、Skill 4 份 references、README/usage/历史验收报告 | 完成记录 |
| B01–B09 RED 核查 | probe 8/8 RED（脚本 SHA-256 `a70f8f82988d4c0ca1cc99aafa950efc5cea2bae76f35b249271ebd2e4418c98`，HEAD `a393ec9`，exit 0，仅写隔离 temp CODEX_HOME）；G0（`magpie/group/reviewer`）静态核对+复跑请求核对：APPROVE_WITH_FIXES，8 项 RED 均真实，B04 probe 已修（读 `runtime["workers"]`）仍 8/8 RED | 本轮实测+独立审核 |
| G0 关闭 | 10×P1+1×P2 逐条关闭：g0-closure.md、plan-task-details.md、state-machines.md、api-contract.md；gate-matrix A01.3=CLOSED | 关闭记录 |
| A05 npm 阻断 | 本机无 Node/npm、无安装授权 → 无构建前端+等价质量门（g0-closure.md P1-10） | 环境实测 |
| P01–P04 PoC | commit `91ee0b1`：`runtime/events.py`（7 测试含两真实进程 50 事件无缺口链完整）、`runtime/locks.py`、`storage/catalog.py`+`projection.py`（注册幂等/冲突/tombstone/未注册不调度/删库重建等价/STALE 重建）、`runtime/attempts.py`（intent 无 result=INTERRUPTED_UNKNOWN 不重发）、`runtime/telemetry.py`（1 万条写入无 fsync 无 seq，遥测丢失不影响发现）、`web/auth.py`（码 128bit/60s/单次/回放 409/过期 401/Origin 403/实例绑定/CSRF）；全量 `154 tests OK, 36.3s` | 本轮实测 |
| G1 独立复核 | `magpie/group/reviewer`（≠ 主开发 free-first）：G1 PASS_WITH_FIXES；CR-001–011 必修、CR-012 可后置；PoC 架构边界确认为可复用种子 | 独立审核 |
| G1 整改 | commit `d25b10c`：OS 级伴生锁（单一持久锁/flock+msvcrt/无 mtime 夺锁/append 无锁内部重放防自死锁）、Envelope v1 完整校验+golden hash、全 mutation 幂等、torn-tail 先恢复（fsync 备份+RECOVERY_RECORDED）、catalog 根约束/run_id/初始 hash、墓碑终态+registration_hash、Quick payload allocation_key、索引原子重建+INDEX_REBUILDING、遥测 max_bytes 截断、交换码并发恰一成功、landing_path 同源校验、Cookie Secure 可选；全量 `172 tests OK, 37.7s` | 本轮实测 |
| G1 复审残留整改 | commit `1f5d8e6`：Envelope 严格（nullable 必填/occurred_at UTC 必填/no bool schema/event_id 唯一/必需幂等 key 双侧强制）、注册校验全在全局锁内+symlink 逃逸测试、索引互斥+checkpoint sidecar+损坏 DB→STALE+并发重建串行、LF-only 字节解析+U+2028/2029 round-trip；全量 `179 tests OK, 38.4s` | 本轮实测 |
| Gate A 全量套件（历史，复审修复前） | 2026-12-03 修复前：`Ran 238 tests in 117.142s / OK`（保留为历史记录；当前为下方 262） | 历史 |
| Gate A Mac E2E（Document） | run `20261203-095746-e830cd6d`：3/4 valid（agy FAILED 本机认证等待超时，按规则不自动重试）；PASS_WITH_NOTES；赢家 C=opencode(95)；揭盲 B=codex/C=opencode/D=claude；事件链 38 条 valid、chain_ok True、COMPLETED+REVEALED、blind_compromised=false | 本轮实测（真实 CLI 运行） |
| Gate A Mac E2E（Build） | run `20261203-100329-2cf29caf`：2/4 valid；agy FAILED（独立验收 FAILED）；claude SUCCESS 但 `tests.commands[0]` 非字符串 → schema 排除（诚实降级）；PASS；赢家 D=opencode(92) | 本轮实测（真实 CLI 运行） |
| Gate A Web smoke（HTTP） | exchange 200（HttpOnly/SameSite=Strict cookie）+ Origin 403 + Origin 缺失 403 + 回放 409 + 过期 401；session 未认证 401；candidates 投影无身份/路径；doctor --rebuild-index 后 history 两 run 可见 | 本轮实测 |
| Gate A Web smoke（浏览器，Chrome+Playwright，GA-001 关闭） | 真实会话 boot：fragment 清除→`#/task`，页面内 `/api/v1/session` 200+CSRF；T28 中文/空格 handle、600 字长文本、`MISSING_TASK` alert、Tab+Enter 键盘、375px 无溢出；任务页创建 run `20261203-110904-cf40238f`（fake CLI，AWAITING_JUDGE/JUDGING/SEALED/单候选）、历史 2 行索引正常、评审匿名槽 A 无身份+冻结裁决可见；未授权 run 评审 403（授权门生效）。截图/JSON：`browser-smoke/README.md` + 4 PNG | 本轮实测 |
| Gate A 复审 PASS | 2026-12-03 独立复审（magpie/group/reviewer ≠ free-first）：GA-001..GA-009 全部关闭，无未关闭 P0/P1；commit `54a2839`；全量 262 OK/124.9s；原探针（BLOCKED→INTERRUPTED、catalog changed path）均已 raise；P2 仅文档一致性 3 处已修正 | 独立审核 |
| Gate A 复审修复（GA-003..GA-009） | `tests/unit/test_gate_a_fixes.py`（21 tests：终态全目标拒绝、BLOCKED→INTERRUPTED raise、SUCCEEDED→FAILED 拒绝、_run 终态拒绝且零变更、未知 intent 拒绝重发、stale live-PID lease→INTERRUPTED、SUCCESS worker 陈旧 lease 不误伤 RUNNING、catalog 全载荷冲突、freeze/reveal 守卫与不可逆、lease 假时钟四态+doctor --scan-leftovers 只读、取消意图先于 kill/故障注入 INTERRUPTED、回放观测证据按 attempt 隔离）；`test_web_api` 授权矩阵+并发 create_key；T32 版本化 fixture；全量 **262 tests OK**（124.9s） | 本轮实测 |

## 历史证据（历史报告，非本轮独立验收）

- Mac Document E2E `20261201-161125-9d2cfcc2`：4/4 有效，PASS_WITH_NOTES，赢家 B=agy（docs/validation/core-acceptance.md）。
- Mac Build E2E `20261201-161406-8d70e0e5`：4/4 有效，PASS，赢家 A=agy。
- Windows Document E2E（start→wait→packet→freeze→reveal）：README 记录，未复跑。
- 历史测试数：84（core-acceptance 报告）→ 119（架构规范编写时）→ 本轮基线 126。私有 runs/ 原始证据未提交。

## 敏感边界

- 真实私有运行数据（runs/）不入 Git、不上传；本索引只记录脱敏结论与文件指针。
- 不读取/输出凭据、Cookie、Token、Authorization 头；模型核验只记录 CLI 暴露的配置/信封元数据。

## Phase B-a 证据（2026-12-03，340 tests OK）

| 项 | 证据 |
|---|---|
| BA01 | tests/unit/evidence/(8) + tests/integration/test_evidence_placement.py(4)；commit 1edae75(RED)/55a3873 |
| BA02 | tests/unit/evidence/(35 含 fixtures) + schemas/{evidence-ref,anchor,manifest-summary,claim,check}.schema.json；commit 0c276f2(RED)/1f458d3 |
| BA03 | tests/unit/review/(12) + tests/security/test_http_adapter.py(canary) + tests/integration/test_review_flow.py；commit b92b9fc |
| BA04 | tests/unit/delivery/(11)；commit e845879 |
| BA05 | tests/integration/test_build_postrun.py；commit 71a77c7 |
| BA06 | tests/security/test_web_evidence_api.py + tests/e2e/test_ba_acceptance.py；commit 1f3de97 |

## Gate B-a 整改（2026-12-03）

| 项 | 证据 |
|---|---|
| P1-1 | ingest.py:146-149 .git 文件跳过；tests/unit/test_ba_remediation + tests/integration/test_build_run |
| P1-2 | review/rule.py:34-38 请求=3+checks；review/evidence.py duplicate 需 rejected check；tests/unit/test_ba_remediation |
| P1-3 | eligibility.py worker_eligible(postrun_verification)；results.py 传入；tests/unit/test_ba_remediation |
| P1-4 | delivery/version.py 自动 supersede；synthesis.py v<N> 文件+validate+DELIVERY_VALIDATED；tests/unit/delivery + test_ba_remediation |
| P1-5 | schemas/worker-result.schema.json 1.0 兼容 anchor_id；test_ba_remediation |
| (a)-(e) | tests/integration/test_build_run.py + tests/unit/test_ba_remediation.py；全部通过 |

## Gate D round-5 remediation + closure（2f47024 / 2297c39）

- git：HEAD 2297c39（代码 2f47024 + closure 2297c39），工作树干净。
- 全量回归：`discover -s tests -t .` → **Ran 597 tests in 183.754s — OK**
  （605 − 8 个继承重复执行 + 1 净增 = 597）。
- RED-on-old-tree（逐条，如实区分承重与回归网）：
  - N1（Web tombstone 422）：test_tombstone_client_errors_are_422_not_500
    在 2f47024 旧树上 **FAIL**（空版本/未知版本落 500）——closure 修复承重。
  - N2：test_holdout_confirm_refused_when_referenced_by_track 与
    test_tombstone_refuses_empty_version 在 2f47024 上已绿（守卫代码即在该
    提交内）——新增回归网，非承重证明，如实标注。
  - round-5 代码提交（vs 9d90f83）：FAILED（1 failure + 4 errors），
    覆盖 cohort 去重、tombstone 版本、TOCTOU、oracle-viewed 唯一性。
- 探针（提交后新鲜复跑）：D1 recall ≤1 ✓；D2 GoldenError ✓；D3 BackupError ✓
  D4 GoldenEntryRefused（信息已改为"re-verify the split"，Track 不可变）✓；
  D5 TrialError ✓；D6 唯一键单测 ✓；D7 别名==sha256(id)[:12]+文件断言 ✓；
  M1 tombstone 案例导出贡献归零 ✓。
- 路由证据：主开发 magpie/group/free-first（单 Agent）；独立评审
  agent_f5f5a267（magpie/group/reviewer，同家族不同模型——评审已声明未达
  "不同模型家族"偏好，如实记录）。

## Gate F（round-2 → round-3）

- round-2（a58b181）：全量 609 OK（386s，skipped=1 = V1 臂 BLOCKED）；协议 smoke 4/4（round-2 版）；
  复审 FAIL（6 P1）→ round-3 整改。
- round-3（302c736 + 084fa83）：全量 611 OK（189s，skipped=1）；F05 性能测试加入后 614 OK（193s）；HTML 良构断言；
  F01 CLI status 跨面；F12 load_usage 真实 cost_status；smoke 安全边界（fake config +
  ARENA_CONFIG 隔离 + 终态）；交付只读预览；packs pack_hash 绑定（结构断言）。复审
  判定代码面 PASS（0 P0/0 P1）→ Gate F 终局 PARTIAL（外部 BLOCKED + 设计问题待裁定）。
- 浏览器 DOM smoke：如实未执行（Playwright 不可用）；协议级替代已验证 wire payload。

## Phase F 第 5 项：性能检查（F05，2026-12-04，本机 darwin arm64）

- 命令：`PYTHONPATH=scripts python3 -m unittest tests.e2e.test_performance_checks -v`
- 实测（温度无关的回归基线，非微基准）：
  - 事件追加 500 条（hash 链 + fsync 持久化）：**2.465s ≈ 203 条/s**（fsync 主导，属设计内耐久成本）；
  - 事件回放 500 条（全链校验）：**0.007s**；
  - SQLite 索引重建 30 runs：**0.084s**；
  - 指标聚合 2000 mappings：**0.001s**。
- 回归上限（测试断言）：append < 30s/500、replay < 5s/500、rebuild < 30s/30 runs、metrics < 2s/2000。
- 结论：无性能阻断项；事件追加为 fsync 持久化成本（设计取舍），回放/重建/聚合均为毫秒级。

## Phase F 补全：M07 画像/排行榜/趋势 + P2 批次（018d9d8，2026-12-04）

- M07（RED→GREEN）：`agent_profiles`（per-agent 去重 confirmed/rejected、precision、attempts 分解）、
  `private_leaderboard`（min_attempts 门控；insufficient_sample 不排名）、`track_record_trend`
  （ISO 周桶、混合 race_type 警告、<5 decided 小桶不显著）；snapshot 自动携带 profiles+leaderboard。
  用例：tests/unit/benchmark/test_metrics.py::M07AgentProfileTests（4）。
- P2 八项修复与用例：agents 生效配置（test_new_pages_smoke 仍绿）；restore 任意分叉拒绝
  （test_restore_refuses_any_post_backup_divergence）；导出 per-report 盐（masking 用例断言
  sha256(salt+id) 且两次导出盐不同）；backup 重叠拒绝（test_backup_dir_overlap_refused）；
  show 最新版本（test_show_prefers_newest_version）；track.schema split enum；evidence 自动重连
  （结构断言无 source.close()）；SSE TTL save/restore。
- 全量：**621 OK（192s，skipped=1）**。
