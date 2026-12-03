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

## 历史证据（历史报告，非本轮独立验收）

- Mac Document E2E `20261201-161125-9d2cfcc2`：4/4 有效，PASS_WITH_NOTES，赢家 B=agy（docs/validation/core-acceptance.md）。
- Mac Build E2E `20261201-161406-8d70e0e5`：4/4 有效，PASS，赢家 A=agy。
- Windows Document E2E（start→wait→packet→freeze→reveal）：README 记录，未复跑。
- 历史测试数：84（core-acceptance 报告）→ 119（架构规范编写时）→ 本轮基线 126。私有 runs/ 原始证据未提交。

## 敏感边界

- 真实私有运行数据（runs/）不入 Git、不上传；本索引只记录脱敏结论与文件指针。
- 不读取/输出凭据、Cookie、Token、Authorization 头；模型核验只记录 CLI 暴露的配置/信封元数据。
