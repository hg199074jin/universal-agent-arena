# Phase R 最终报告（2026-12-04）

仓库：https://github.com/hg199074jin/universal-agent-arena
分支：feat/arena-v3-program（未合并 main，等用户决定）
审核基准：5232758（联合整改交接包 a13d195）

## 提交序列

| 提交 | 内容 |
|---|---|
| 5a50720 | R0：基线冻结 + R04 P0 fail-closed（固定评分生产路径关闭） |
| 00e83d8 | R01 权威写路径收敛 + R02 CAS/幂等 + R03 CLI-only + R05–R09 评审引擎修复 |
| 5584455 | R10 持久映射 + R11 统一聚合 + R12 三臂 + R13–R18 Web 切片 |
| 9229faa | R19/R20 文档（初版结论） |
| c98c682 / 4223f22 | CLI 兼容超时与报告口径 |
| 266fd48 / 2b77668 | **Gate R 整改轮 1**（首轮独立终审 FAIL：3 Critical + 9 Important） |
| 65e5945 | **Gate R 整改轮 2**（第二轮独立终审 FAIL：3 Critical + 4 Important；含一次性实测发现的关键竞态） |
| 5c2cb0e / 5920c27 | **Gate R 整改轮 3**（第三轮独立终审 PASS on 轮-2 范围；残留 N1–N5 关闭） |
| 37b45e3 | **完成度审计关闭**（对照 50 项验收矩阵：真实 Deep 阶段 + 生产链接线、scoped 授权只读、R-T18/R-T04/R-T02 证据） |

## 独立终审轮次（如实记录）

| 轮次 | 结论 | 主要发现 |
|---|---|---|
| 1 | FAIL | R10 映射未折叠 active projection；R11 Web 未接入统一聚合；R15 app.js TDZ；R06 预算键读错；R08 仲裁可被覆盖；R09 部分计费/墙钟/绕过；R01 伪造可绕过；R12 缺 env 默认 |
| 2 | FAIL | C1 `Path("")` 把 V3 当 V1 执行；C2 重复测试类静默吞掉 2 项；C3 Web/CLI 指标分叉且无 oracle 时 confirmed 被算 FP；I1 用量账本丢失；I2 单调钟/int/部分变更；I3 伪造仍可绕过；I4 测试自证 |
| 3 | PASS（轮-2 范围） | 8 项轮-2 发现全部确认修复、无新 Critical；残留 Important N1–N4 + 证据缺口 N5 → 本轮全部关闭（见下） |

## 实测发现的关键缺陷（非评审发现，由现场取证定位）

**读路径写 manifest → 覆盖生产者新状态**：`refresh_run_state` 在视图与事件流不一致时
`save_manifest()`，把读进程的陈旧内存副本落盘，覆盖 runner 刚写入的新状态
（实测：活动 run 从 JUDGING 回退为 RESULTS_FROZEN 并永久停滞；CLI 兼容 e2e 4/10 失败）。
修复：读取路径对状态视图零写入（分歧只进 append-only 事件流 + `authoritative_state`），
死 runner / 陈旧 lease 的恢复仍保留其写权。回归测试
`test_read_path_never_writes_manifest`（断言字节与 mtime 不变，已做负控制验证），
修复后同一 e2e 6/6 + 3/3 通过。

## 20 项整改状态

| 任务 | 状态 | 证据 |
|---|---|---|
| R01 权威事件源 | PASS_AUTOMATED | canonical_state 以事件流为准；伪造 manifest 不通行；写路径单一入口；读取只标记不降级（flap 修复） |
| R02 原子 CAS/幂等 | PASS_AUTOMATED | 严格 expected_version（422/409）；per-run 临界区；create_key 会话作用域 |
| R03 Build Apply CLI-only | PASS_AUTOMATED | 已授权 Web 请求后端 403 CLI_ONLY；plan 无冻结绑定即拒；CLI 路径完整 |
| R04 真实评分（P0） | PASS_AUTOMATED | score_source 强制；无评估器 → INCOMPLETE；事件诚实 |
| R05 独立基线 | PASS_AUTOMATED | 基线内容仅 task/input/rubric/extractor，候选派生被移除；篡改保护保留 |
| R06 Review 1+1 | PASS_AUTOMATED | 冻结配置预算；嵌套 findings[].evidence_refs 核验 |
| R07 HTTP 适配器 | PASS_AUTOMATED（链路）+ 真实 probe BLOCKED_EXTERNAL | 协议适配/usage 分类/intent-result；**已接入 Deep 生产链**（runner→resolve_judge_evaluator）；真实端点需授权 |
| R08 Deep 挑战/修正/仲裁 | PASS_AUTOMATED（协议级）+ 真实模型 BLOCKED_EXTERNAL | 两挑战者各一次批量真实请求（refs 核验、互不可见）；集中修正（撤回免新证据/新主张须新有效证据/旧新 hash 绑定）；Chief 证据仲裁（非投票、少数意见保留、无证据→unresolved）；无适配器 → 不伪造、INCOMPLETE |
| R09 预算账本 | PASS_AUTOMATED | 线程锁 + run 级共享文件账本（原子替换）；并发抢最后额度恰一赢家；超 cap reached 落盘 |
| R10 持久映射 | PASS_AUTOMATED | MAPPING_PROPOSED/CONFIRMED/REJECTED/SUPERSEDED 追加事件；复合 ID；pending 表 |
| R11 统一聚合 | PASS_AUTOMATED | TP=confirmed∩冻结oracle；FN 完整评测；pending 单列；superseded 过滤；CLI/Web 同源 |
| R12 三臂 | PASS_AUTOMATED（框架） | direct/V1 worktree/V3；结构化 env 探测替代无条件 skip；V1 回归如实报告 |
| R13 跨端授权 | PASS_AUTOMATED | arena web --run 一次性作用域授权，**默认只读**（写 403 RUN_READONLY）；第二会话/重放/过期/跨实例/伪造落地全部拒绝（ADR-R01） |
| R14 Pack 导入 | PASS_AUTOMATED | 硬禁用开关（操作员启用）；schema/hash 绑定既有 |
| R15 证据三栏 | PASS_AUTOMATED | claims→anchors→checks payload + 前端栏 |
| R16 Document 交付 | PASS_AUTOMATED | Web 只读 plan/preview 验证；执行走 CLI |
| R17 工作台数据 | PASS_AUTOMATED | history 统一聚合（CLI/Web/export） |
| R18 浏览器 DOM | PASS_AUTOMATED（结构）+ 实机 runbook | 七模板/路由契约测试 + Playwright 实机证据 |
| R19 真实验收准备 | PASS（准备） | 外部项结构化登记；内部缺口按 INCOMPLETE_INTERNAL 实现 |
| R20 终审 | 本报告 | 全量回归 + 台账统一 |

## 轮-3 终审残留项关闭（2026-12-05）

第三轮终审 PASS（轮-2 范围）后，其 Important 残留全部关闭（提交见下表）：

- **N1**：V1 身份验证从路径相等升级为**观测 git HEAD == 冻结基线 2a441d3**
  （同仓库任何其他检出都会被路径检查放行）；回报 v1_sha 为观测值；env 派生
  resolve 补 OSError 防护。回归测试含真 git 仓库负控制。
- **N2**：wait_run 在权威终态即返回（生产者 append 后崩溃的视图陈旧窗口
  不再挂死读者）。
- **N3**：恢复以派生状态门控，权威终态 run 不被读侧翻成 INTERRUPTED。
- **N4**：oracle 解析 CorruptStream fail-closed；evaluate status 增
  no_oracle（有裁定无 oracle 集合时不再误报 no_verdicts）。
- **N5**：账本回归齿补上（断言 budget-ledger.json 存在 + reached 落盘），
  并修复超 cap 不落盘 reached 的真实缺口（持久化先于异常抛出）。

Minor（M2 tmp 名冲突 / M3 web 死代码 / M5 重复适配器 / M6 捕获面 / M7 文档
口径）登记为后续工单，非 Gate R 阻塞；O1–O3（_run 恢复身份、cohort 标签语义、
trend_buckets 无调用者）为既有问题，超出本次提交范围。

## 完成度审计（对照 50 项验收矩阵逐项取证，2026-12-05）

终审 PASS 后按 `08-acceptance-matrix.md` 逐项核对**测试证据**，发现"套件绿但验收项
未满足"的真实缺口并全部关闭（不以形式化测试冒充）：

- **真实智能评审未真正落地（R-T26/27/28，J02 核心）**：Deep 的挑战/修正/仲裁阶段是
  确定性脚手架（挑战仅两个编号占位、修正永远 `new_refs=[]`、仲裁永远 unresolved），
  且 **runner 从未把 judge_evaluator 接入 Deep——生产 Deep 永远 INCOMPLETE**。三轮独立
  评审均未抓到。现已实现：`review/evaluators.py`（judge/challenger/correction/chief
  同一真实协议，严格 schema fail-closed；从 `config.http_api` 解析，未配置→诚实 None）；
  两挑战者各一次批量真实请求（refs 对冻结锚点核验、互不可见、逐调用记账）；集中修正
  （撤回免新证据，新主张须新有效证据，旧/新 hash 绑定）；Chief 证据仲裁（匿名裁判、
  非投票、保留证据支持的少数意见、无证据→unresolved）；runner 接线并记录
  `evaluator_source`。RED 15 项，Chief 证据守卫与新证据守卫均经负控制验证。
- **scoped 授权越权（R-T42）**：CLI 签发的 scoped grant 原等同全权（可 cancel/decide/
  reveal），违反 ADR-R01"默认最小读权限，明确批准写"。现默认只读，7 项负例测试，
  负控制验证。
- **R-T18/R-T04**：补私有 oracle 不进 baseline、manifest 删除 fail-closed 测试。
- **R-T02**：`joint-review.md` 此前为存根（J02–J18 标 PENDING_REPRO 从未回写），已逐项
  回填真实处置与测试证据。

## 回归

- `PYTHONPATH=scripts python3 -m unittest discover -s tests -t .`
  → **726 项：0 失败、2 项结构化 skip**（V1 worktree 未提供 / 其他外部）。
  轮-3 期间出现两次 1-failure 偶发，11 次复跑均无法复现（如实登记）。
- `python3 -m compileall -q scripts tests` OK；`node --check app.js` OK。
- 修复过程中定位并消除一个生产级竞态（见上节），此前 CLI 兼容 e2e 失败率 4/10，
  修复后 6/6 + 3/3 全部通过。

## 红线合规

- 未修改 Magpie 路由、未写死模型 ID、未新增费用、未装全局软件。
- 未上传真实企业资料/密钥；敏感证据仅本机。
- 未自动合并 main / 未 force push / 未开 PR / 未部署。
- Windows V3 真机、真实模型 probe、人工核对、V1 worktree 对照：外部 BLOCKED，未冒充。
- 历史评审记录保留，未改写；P0/P1 未降级。

## 轮-4 终审 FAIL → I1–I5 关闭（2026-12-05）

轮 4 终审（无 Critical）判 FAIL：5 项 Important——I1 非 JSON 裁判文本整 run 崩溃；
I2 不可用回答被记成"无质疑/无新证据/无首席"且 Deep COMPLETED；I3 真实挑战/修正/少数意见
未落盘（Web 载荷永远空）；I4 只读 scoped 会话仍可 create_run 自授全权 + 实例级写；
I5 生产载荷不含证据内容（真实模型引用全部"未验证"）。全部关闭（详见 red-evidence.md）：

- I1/I2：任何角色的非 JSON / 缺结构答案 → `EvaluatorOutputError` → 该阶段
  INCOMPLETE + 真实原因（永不当成合法空结果）；`{"challenges": []}` 等结构完好的
  空答案仍是显式缺失（两种语义都有测试锁死）。
- I3：`review/challenges/{id}.json`（挑战+状态+少数意见+chief minority+record_hash）
  与 `review/correction/correction.json` 原子落盘；冻结 dispute 记录永不改写；
  Web 载荷合并展示（HTTP 端到端读盘验证）。
- I4：`Session.scoped_readonly`——create_run/plans/packs/golden 系列六个实例级写
  路由统一 403 RUN_READONLY；logout 不受影响。
- I5：每角色载荷携带匿名主张 + 冻结锚点有界摘录 + L1/L2 检查 + 首轮 refs +
  rubric hash（绝不泄露候选身份）；外部 egress 仍受 `allow_external_egress` 门控，
  真实模型 grounding 质量待真实 probe（登记 unresolved.md）。

同步 Minor：M2–M7/M9–M12/M15/M16。负控制验证 I1/I2/I3/I4 守卫。

回归：**736 OK / 0 fail / 2 structured skip**。

## Gate R 结论（轮-3 终审 PASS + 残留项关闭）

- 三轮独立终审：轮 1 FAIL（3C+9I）、轮 2 FAIL（3C+4I+关键竞态）、**轮 3
  PASS（轮-2 范围，无新 Critical）**。
- 轮-3 残留 Important N1–N4 与证据缺口 N5 全部关闭，每项带可复现回归测试
  （N1/N3/N5 经负控制验证）。
- 全量回归 726 OK / 0 fail / 2 structured skip；轮-3 期间 2 次偶发失败
  11 次复跑无法复现，如实登记。
- 第二轮修复中定位并消除 1 个生产级读路径竞态（读侧写 manifest 覆盖生产者
  新状态），回归测试 test_read_path_never_writes_manifest 负控制验证。
- 终审后的完成度审计按 50 项验收矩阵逐项取证，额外关闭：真实智能评审阶段
  （挑战/修正/Chief）与 Deep 生产链接线、scoped 授权只读、R-T18/R-T04 证据、
  R-T02 台账回写——这些是三轮评审未抓到而验收矩阵明确要求的项目。
- **代码面 Gate R：PASS（自动化/协议级，绑定至最终独立终审 SHA `5b570b7`）**。
  五轮独立评审全部闭环（轮 1–3 逐轮收敛、完成度审计、补审轮、CR-001–005
  闭环），最终 SHA `5b570b7` 经独立终审 PASS（无 Critical / Important 残留）。
  外部阻断不变且**必须如实区分**：
  真实模型 Deep probe（链路已接通，需授权端点/凭据）、Windows V3 真机、
  浏览器实机 run、人工核对、V1 worktree 对照均为 BLOCKED_EXTERNAL，未冒充、
  未降标准——这些需操作员授权/真机执行，不属于代码整改可关闭范围。
  按 08-acceptance-matrix 门禁：R6 的 "Gate R CODE PASS" 成立；原 Gate F
  必选真实项全部通过前 **不得宣告 FULL PASS**。

## Phase R follow-up 状态指针（2026-12-05，不改写上文历史事实）

上文 `5b570b7` 的 CODE PASS 自报已被外部复审（`b70b215`）重新打开。随后的
Phase R follow-up 按 `docs/implementation/phase-r-followup/` 的 09–12 竖切片
完成 V0–V11 整改；新的证据台账、28 项追加验收、外部阻断和最终独立终审结论见：

- [phase-r-followup/final-report.md](../phase-r-followup/final-report.md)
- [phase-r-followup/progress.md](../phase-r-followup/progress.md)
- [phase-r-followup/acceptance-evidence.md](../phase-r-followup/acceptance-evidence.md)
- [phase-r-followup/review.md](../phase-r-followup/review.md)

本文件上文的 20 项/50 项历史状态与提交序列保留，不因新报告而回溯改写；新的
Gate R 结论只以 follow-up 的最终代码 SHA 和独立终审为准。真实模型/Windows/
人工项仍为 BLOCKED_EXTERNAL，不能由本指针推断为 FULL PASS。
