# Universal Agent Arena — V1.5→V3.0 最终报告（draft，待 F13 终审后定稿）

分支：`feat/arena-v3-program`（worktree /Volumes/ORICO/Projects/universal-agent-arena-v3-program）
基线链：a6ba142（Phase 0/1–5 核心）→ 2a441d3（G0/G1）→ 54a2839（Gate A）→ d3ff96c（Gate B-b）→ a5f929b（Gate C）→ c8786ca（Gate D 终局 PARTIAL）→ 78c113b（Gate F 代码面）

## 1. 各阶段门禁结果

| Gate | 结果 | 终局 SHA | 说明 |
|---|---|---|---|
| G0/G1 | 通过 | 2a441d3 | PoC 硬门 |
| A | PARTIAL | 54a2839 | T00–T32 自动化；Windows BLOCKED（D06） |
| B-a / B-b | PARTIAL | 98f136f / 5ee6ac7 | BA/BB 全自动化；HTTP API 授权与渲染实测外部项 BLOCKED（D18） |
| C | PARTIAL | a5f929b | 六策略 e2e、CLI/Web 同哈希、pack 隔离；真实模型/Windows/渲染 BLOCKED |
| D | PARTIAL | c8786ca | 代码级 PASS（独立评审）；D01–D05、黄金集两步门禁、Track 冻结、cohort 指标、导出脱敏、restore fail-closed |
| F | 待终审 | 78c113b | F01 跨面链路、F07 幂等重建、F10 七页 UI；Windows BLOCKED |

## 2. 测试规模（提交后复跑）

- 全量：`PYTHONPATH=scripts python3 -m unittest discover -s tests -t .` → **603 tests OK**（185s，78c113b 提交后复跑）。
- 构成：unit（M01–M10、R01–16、B01–09）+ security（70：web auth/CSRF/Origin、BB 负例、D 契约、pack 隔离 oracle 泄漏负例）+ e2e（CLI 全链路、跨面链路、install/rollback、direct vs V3 配对）。
- 安全分级：**Tier 1**全绿（鉴权/CSRF/Origin/隔离负例）；**Tier 2 严格隔离（Docker/VM）：未实现/未验证（可选能力，如实声明，不称全绿）**。

## 3. 如实 BLOCKED 清单（外部阻断，不冒充）

| 项 | 阻断原因 | 归属 |
|---|---|---|
| Windows 真机（T09/T14 Windows 子项、T31） | 本机无 Windows 环境；禁止 mock/Linux 冒充 | 需 Windows 实机 |
| 真实模型费用观测 | 无 API 额度授权；未知费用保持 null（不记 0） | 需费用授权 |
| D-T13 / BA-T12 等人工核对项 | 人工项不自证 PASS；操作员核对未完成 | 需人工执行 |
| V1 基线对照臂（F12） | 基线 worktree 无环境（环境依赖不在 V3 分支内） | 需 V1 环境 |
| Mac 渲染实测 | Chrome DevTools 渲染面（浏览器 GUI）未在本轮执行 | 需渲染环境 |

## 4. Mac 实测范围（本机 darwin arm64）

- 真实 CLI 进程全链路（start→wait→verify→freeze→reveal→history）通过（fake CLI fixtures）。
- Web 工作台 HTTP 契约（真实 socket，会话+CSRF+Origin）全绿。
- 跨面链路（CLI 创建 → Web 索引 → CLI 导出）单行一致。
- 以上即 Mac 侧自动化闭环；浏览器渲染面未覆盖（见 §3）。

## 5. M07 与 P2/Minor 遗留（转入 backlog）

- **M07 画像/趋势/Pareto（05-phase-d.md D04 要求）为 PARTIAL**：当前只有 cohort 级 precision/recall、unique_contribution、attempt 分母与推荐边界；按 agent 的趋势/Pareto/画像聚合未实现——如实标注，不冒充 Gate D 完整。

- restore 只对 tombstone 分叉拒绝（备份后的确认/trial 事件可被静默覆盖）——建议对任何分叉拒绝或告警。
- 无盐别名可链接（export 别名 sha256 前缀无 per-run 盐）；backup_root rmtree 无重叠防护。
- show(version=None) 偏好旧确认；test_web_d_contracts 用例名与实际路径不符。
- track.schema.json 未约束 split 取值集。
- ui：evidence 页依赖 JS（无 noscript 降级文案）；packs 页为说明页（CLI-only 面，实测无内容可加载）。
- M1 导出口径：删除案例的确认事件不再计入（已修复并测试）。

## 6. 安全边界（全程遵守）

不修改 Magpie 路由；不写死模型 ID；不建账户/收费/云端；不伪造任何结果；P0/P1 未降级；Windows 不冒充；不自动 merge main（不 force push、不开 PR）。
