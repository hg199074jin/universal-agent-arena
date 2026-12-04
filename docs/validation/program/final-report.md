# Universal Agent Arena — V1.5→V3.0 最终报告（Gate F 终局 PARTIAL）

分支：`feat/arena-v3-program`（worktree /Volumes/ORICO/Projects/universal-agent-arena-v3-program）
基线链：a6ba142（Phase 0/1–5 核心）→ 2a441d3（G0/G1）→ 54a2839（Gate A）→ d3ff96c（Gate B-b）→ a5f929b（Gate C）→ c8786ca（Gate D 终局 PARTIAL）→ 78c113b（Gate F 代码面）→ a58b181（round-2 整改）→ 302c736/084fa83（round-3 整改）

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

- 全量：`PYTHONPATH=scripts python3 -m unittest discover -s tests -t .` → round-3 HEAD（084fa83）实测 **610 tests OK（skipped=1）**（189s）。
- 构成：unit（M01–M10、R01–16、B01–09、web 结构+协议 smoke）+ security（70）+ e2e（CLI 全链路、跨面链路、install/rollback、direct vs V3 配对）。
- 安全分级：Tier1（鉴权/CSRF/Origin/隔离负例）全绿；**Tier 2 严格隔离（Docker/VM）：未实现/未验证（可选能力，如实声明，不称全绿）**。

## 3. 如实 BLOCKED 清单（外部阻断，不冒充）

| 项 | 阻断原因 | 归属 |
|---|---|---|
| Windows 真机（T09/T14 Windows 子项、T31） | 本机无 Windows 环境；禁止 mock/Linux 冒充 | 需 Windows 实机 |
| 真实模型费用观测 | 无 API 额度授权；未知费用保持 null/unknown（不记 0） | 需费用授权 |
| D-T13 / BA-T12 等人工核对项 | 人工项不自证 PASS；操作员核对未完成 | 需人工执行 |
| V1 基线对照臂（F12） | 基线 worktree 无环境；以 skipTest(BLOCKED) 如实记账 | 需 V1 环境 |
| direct-vs-V3 质量对照 | 两臂到达态配对已测（墙钟秒 + usage cost_status 真实聚合），但黄金集 point 映射的质量对照无数据 | 需黄金集人工映射 |
| Mac 浏览器 DOM smoke（新四页） | Playwright 本会话不可用（Gate A 工具链未保留）；协议级 smoke 替代 | 需 Playwright 环境 |

## 4. Mac 实测范围（本机 darwin arm64）

- 真实 CLI 进程全链路（fake CLI fixtures）＋ Web HTTP 契约（真实 socket，会话+CSRF+Origin）＋ 跨面链路（CLI 创建 → Web 索引一行 → CLI status 同状态空间）。
- 协议级渲染 smoke：真实 handle→会话→Web 创建 run（fake CLI config 经 config_ref）→ SSE 命名事件 wire、/packs、/agents、verdict payload 断言。
- 浏览器渲染面未覆盖（见 §3）——协议层已验证，DOM 层未验证。

## 5. M07 与 P2/Minor 遗留（转入 backlog.md Gate F 段）

- **M07 画像/趋势/Pareto（05-phase-d.md D04 要求）为 PARTIAL**：只有 cohort 级指标与推荐边界；按 agent 的趋势/Pareto/画像聚合未实现——如实标注。
- 交付执行（deliver execute/export/apply）为 CLI-only 设计取舍（已交操作员，D43），Web 交付页呈现 verdict/scorecard 与导出指针。
- Web 会话读 CLI 创建的 run（R16 授权模型）为设计问题（交操作员）；packs 页已加载目录事实。
- restore 只对 tombstone 分叉拒绝；导出别名无盐；agents 页读 default_config；F11 clean 环境为临时 HOME 模拟等——详见 backlog.md。

## 6. 安全边界（全程遵守）

不修改 Magpie 路由；不写死模型 ID；不建账户/收费/云端；不伪造任何结果；P0/P1 未降级；Windows 不冒充；不自动 merge main。
