# Universal Agent Arena — V1.5→V3.0 最终报告（Gate F 终局 PARTIAL）

分支：`feat/arena-v3-program`（worktree /Volumes/ORICO/Projects/universal-agent-arena-v3-program）
基线链：a6ba142（Phase 0/1–5 核心）→ 2a441d3（G0/G1）→ 54a2839（Gate A）→ d3ff96c（Gate B-b）→ a5f929b（Gate C）→ c8786ca（Gate D 终局 PARTIAL）→ 78c113b（Gate F 代码面）→ a58b181（round-2 整改）→ 302c736/084fa83（round-3 整改）→ 018d9d8（M07+P2）→ **3a5e045（同步 origin/main：Windows 真机工作流五缺陷修复合入）**

## 1. 各阶段门禁结果

| Gate | 结果 | 终局 SHA | 说明 |
|---|---|---|---|
| G0/G1 | 通过 | 2a441d3 | PoC 硬门 |
| A | PARTIAL | 54a2839 | T00–T32 自动化；Windows BLOCKED（D06） |
| B-a / B-b | PARTIAL | 98f136f / 5ee6ac7 | BA/BB 全自动化；HTTP API 授权与渲染实测外部项 BLOCKED（D18） |
| C | PARTIAL | a5f929b | 六策略 e2e、CLI/Web 同哈希、pack 隔离；真实模型/Windows/渲染 BLOCKED |
| D | PARTIAL | c8786ca | 代码级 PASS（独立评审）；D01–D05、黄金集两步门禁、Track 冻结、cohort 指标、导出脱敏、restore fail-closed |
| F | **PARTIAL**（round-3 代码面 PASS：0 P0 / 0 P1） | 084fa83 | F01/F07/F10 + 三轮整改；Windows/真实模型/人工/V1 臂/DOM smoke BLOCKED；设计问题三项交操作员 |

## 2. 测试规模（提交后复跑）

- 全量：`PYTHONPATH=scripts python3 -m unittest discover -s tests -t .` → round-3 HEAD（084fa83）实测 611 OK；F05（614）；M07+P2（018d9d8）621 OK；同步 main 五缺陷修复（3a5e045）实测 **631 tests OK（skipped=2）**（192s；第 2 个 skip 为 Windows 专属 ACL 用例，与交接文档预期一致）。
- 构成：unit（M01–M10、R01–16、B01–09、web 结构+协议 smoke）+ security（70）+ e2e（CLI 全链路、跨面链路、install/rollback、direct vs V3 配对）。
- 安全分级：Tier1（鉴权/CSRF/Origin/隔离负例）全绿；**Tier 2 严格隔离（Docker/VM）：未实现/未验证（可选能力，如实声明，不称全绿）**。

## 3. 如实 BLOCKED 清单（外部阻断，不冒充）与补验收命令

| 项 | 阻断原因 | 补验收命令（条件满足后执行，留证据回写 evidence-index） |
|---|---|---|
| Windows 真机（T09/T14 Windows 子项、T31） | 本机无 Windows 环境；禁止 mock/Linux 冒充。**注**：origin/main 的并行工作流已在 Windows 11 真机验证 V1 代码四人满编 4/4（main `625637c`），该批五项修复已合入本分支；但 **V3 分支本身仍未在 Windows 实机验证**，维持 BLOCKED | Windows 11 + Git Bash：`git clone -b feat/arena-v3-program <repo> && cd universal-agent-arena` → `export PYTHONPATH=scripts && python -m unittest discover -s tests -t .`（PowerShell：`$env:PYTHONPATH="scripts"; python -m unittest discover -s tests -t .`）→ 真链路 `python scripts/arena.py start --task TASK.md --input <dir> --workspace-type Document --root <root>` + `wait/status/freeze/reveal` 全程 + Windows 伴生锁/进程树路径逐项记录 |
| 真实模型费用观测 | 无 API 额度授权；未知费用保持 unknown（不记 0） | 获得费用授权后：以真实 agent 配置 `python scripts/arena.py start --task TASK.md --input <dir> --workspace-type Document --strategy race --root <root>` → `wait` → `python scripts/arena.py history --cohort production`，确认 usage cost_status=actual 且费用字段非 unknown |
| D-T13 / BA-T12 等人工核对项 | 人工项不自证 PASS；操作员核对未完成 | TTY 下 `python scripts/arena.py golden propose --case-id <id> --version 1.0.0 --input-hash <sha256> --oracle-version v1 --split dev --claim "<真理>"` → `arena golden show --case-id <id>`（人工核对 claim）→ `arena golden approve --case-id <id> --version 1.0.0 --redaction-confirmed --authorization-ref <ref> --reason "<理由>" --oracle-reviewed-hash <由 show 推导>`；BA-T12 按 docs/validation/phase-b-a 验收矩阵逐项签核 |
| V1 基线对照臂（F12） | 基线 worktree 无环境；以 skipTest(BLOCKED) 如实记账 | `git worktree add ../arena-v1 2a441d3` → 在 V1 环境装好依赖 → 移除 tests/e2e/test_phase_d_acceptance.py 的 skipTest 并接入 V1 臂 → `PYTHONPATH=scripts python -m unittest tests.e2e.test_phase_d_acceptance -v` |
| direct-vs-V3 质量对照 | 两臂到达态配对已测（墙钟秒 + usage cost_status 真实聚合），但黄金集 point 映射的质量对照无数据 | 先按上两行完成黄金集 propose/approve 人工映射 → `PYTHONPATH=scripts python -m unittest tests.e2e.test_phase_d_acceptance -v` 复跑，产出两臂 point 级 precision/recall 对照 |
| Mac 浏览器 DOM smoke（新四页） | Playwright 本会话不可用（Gate A 工具链未保留）；协议级 smoke 替代 | 获授权后 `python -m pip install playwright && python -m playwright install chromium` → 复用 Gate A launchctl 启动方法（docs/validation/program/browser-smoke/README.md）→ headless Chrome 依次导航 `#/evidence`、`#/delivery`、`#/agents`、`#/packs`，各断言 ≥1 条真实数据行（截图入 browser-smoke/） |
| Tier 2 严格隔离（Docker/VM） | 未实现/未验证（可选能力，如实声明不称全绿） | 无补验命令——设计裁定保留可选；如启用需先出隔离方案评审，再以对应平台负例验证后方可标 verified |

## 4. Mac 实测范围（本机 darwin arm64）

- 真实 CLI 进程全链路（fake CLI fixtures）＋ Web HTTP 契约（真实 socket，会话+CSRF+Origin）＋ 跨面链路（CLI 创建 → Web 索引一行 → CLI status 同状态空间）。
- 协议级渲染 smoke：真实 handle→会话→Web 创建 run（fake CLI config 经 config_ref）→ SSE 命名事件 wire、/packs、/agents、verdict payload 断言。
- 浏览器渲染面未覆盖（见 §3）——协议层已验证，DOM 层未验证。

## 5. M07 与 P2/Minor 遗留（转入 backlog.md Gate F 段）

- **M07 画像/排行榜/趋势（05-phase-d.md D04 要求）：已完成（018d9d8）**——`agent_profiles()`（每 agent 去重 TP/FP、precision、attempt 分解）、`private_leaderboard()`（样本量门控、insufficient_sample 不排名）、`track_record_trend()`（ISO 周桶、混合 race_type 不合并、小桶不显著）；snapshot/导出自动携带 agent_profiles + leaderboard；趋势通过 `MetricsInput.track_events` 输入。RED→GREEN 4 用例。
- 交付执行（deliver execute/export/apply）为 CLI-only 设计取舍（已交操作员，D43），Web 交付页呈现 verdict/scorecard 与导出指针。
- Web 会话读 CLI 创建的 run（R16 授权模型）为设计问题（交操作员）；packs 页已加载目录事实。
- restore 只对 tombstone 分叉拒绝；导出别名无盐；agents 页读 default_config；F11 clean 环境为临时 HOME 模拟等——详见 backlog.md。

## 6. 安全边界（全程遵守）

不修改 Magpie 路由；不写死模型 ID；不建账户/收费/云端；不伪造任何结果；P0/P1 未降级；Windows 不冒充；不自动 merge main。

## 7. Phase F 交付矩阵（12 项逐项映射，含遗留/待裁定登记）

| # | Phase F 要求 | 状态 | 证据 / 遗留 |
|---|---|---|---|
| 1 | 全部功能跨模块集成 | 完成 | 631 tests OK；F01 跨面链路；M01–M10 traceability（traceability.md） |
| 2 | 所有阶段全量回归 | 完成 | `discover -s tests -t .` 631 OK（skipped=2 = V1 臂 BLOCKED + Windows 专属 ACL 用例） |
| 3 | 累计非阻断问题集中修复 | **完成（018d9d8 + 3a5e045）** | Gate F 段 8 项 P2 全部修复并测试：agents 页读生效配置（resolve_config）；restore 拒绝任何备份后分叉（非仅 tombstone）；导出别名 per-report 盐（防跨报告链接）；backup_dir 与数据根重叠拒绝；show(version=None) 最新事件优先；track.schema split enum；evidence 页 EventSource 自动重连（Last-Event-ID）；smoke SSE TTL 保存/恢复；**另合入 origin/main 并行工作流五项真机缺陷修复（3a5e045）**：Windows 目录 DACL/`_private_mkdir`、opencode `.cmd` 垫片解析、agy 信封 error→`authentication_required`（macOS 同样受益）、完整性否决改 run-scoped（单 worker 冻结失败不再连坐）、`utf-8-sig` BOM 容忍 + runner 子进程 `-X utf8`（macOS 同样受益）；冲突按交接原则解决（v3 结构 + 保留新规则），main 新增回归用例按 v3 资格规则补 `cleanup_verified` |
| 4 | Web 交互/易用性 | 完成（诚实降级） | 七页 + evidence 预检/错误追加 + delivery 只读预览；**写交付 CLI-only（D43 设计取舍，待操作员裁定）** |
| 5 | 性能检查及优化 | **完成（实测）** | tests/e2e/test_performance_checks.py：append 500=2.465s(≈203/s, fsync 设计成本)、replay 500=0.007s、rebuild 30 runs=0.084s、metrics 2000=0.001s；上限断言防回归；明细见 evidence-index F05 段 |
| 6 | 安全负向测试 | 完成 | security 70 项（auth/CSRF/Origin/pack 隔离 oracle 泄漏负例/D 契约负例） |
| 7 | 数据恢复及备份测试 | 完成 | restore fail-closed（tombstone 不复活）、哈希校验、回放完整性；F07 幂等重建 |
| 8 | CLI/Skill/Web 完整端到端 | **完成（按 R16 冻结授权模型验收）** | CLI↔CLI 全链路、Web↔Web（会话创建 run）全链路、Skill 模板与 CLI 命令一致均已验收（F01 + protocol smoke）。CLI 创建的 run 在 Web 评审/证据/交付页 403 是 R16 冻结授权模型的设计内行为（非缺陷、非环境阻断）：跨面读取不在授权范围；如未来放开属架构变更，已登记设计问题（D43–D46），未擅自改动冻结架构 |
| 9 | Mac/Windows 真实环境 | Mac 完成 / Windows BLOCKED | §3 逐项补验收命令 |
| 10 | 单 Agent/V1/V3 质量对照 | 部分完成 | direct vs V3 到达态配对实测（墙钟秒 + usage cost_status）；V1 臂 skipTest BLOCKED；质量映射 BLOCKED —— §3 补验收命令 |
| 11 | 独立终审 | 完成 | Gate A–F 每阶段独立评审；Gate D 11 轮、Gate F 4 轮（3 FAIL→PASS code）；模型同家族（跨家族复核可选） |
| 12 | 安装/配置/使用/回滚文档 | 完成 | usage.md（配置优先级/七页/Phase D CLI）、test_install_rollback、README、release.md |

**待操作员裁定（3 项）**：① Web 会话读 CLI 创建的 run（R16）；② `POST /api/v1/packs` Web 面去留；③ Web 交付写动作是否 CLI-only。裁定前不属代码缺陷、不阻碍已交付证据链。

**P2 状态（018d9d8）**：Gate F 段 8 项全部修复并回归测试通过（621 OK）——详见 §7 第 3 行与 backlog.md 已修复标注。
