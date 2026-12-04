# 03 WP1 · 真正的 Standard Review 与 Deep 闭环

覆盖 F-R01–05；与 WP2-a 共用请求/预算事务。文件名及 API 可沿用现有，建议改最少模块，不新造独立系统。原固定评分已删除，保留 no evaluator→INCOMPLETE、CR-001–005、严格匿名和不可变记录。

## 1. 实际 Standard Review（F-R01）
修改 scripts/arena/review/evidence.py, evaluators.py, runner.py, judge_packet.py。原 run_review 只调用确定性 rule/evidence，runner 仅 Deep 才 resolve evaluator。确定性检查保留并明确角色 deterministic_rule/deterministic_evidence。
- 在生产 Review 入口解析已冻结 config 和有效 rubric；Standard 和 Deep 使用同一真实 evaluator 适配及只读工具，不重复无价值的独立调用。Standard 执行者产出→候选冻结→确定性规则→独立 Evidence/Domain 主张级评审→记录/裁决。Deep 复用必要已有判断而非重复 Standard AI，按冻结计划编排。
- evaluator 增加 kind=evidence_domain（或复用现有通用角色但输出严格主张 schema）。输入指定匿名候选 ID/hash、实际 rubric 内容及 hash、task/input 基线、真实证据锚点/按需工具；输出每 claim 的 support/sufficiency、supporting/counter refs、reason、limitations、recommendation；必须覆盖必选候选与主张，缺失项 unresolved，不因空列表算完成。
- 评分及结论绑定来源(request_id/check_id/人工记录)、实际版本、rule version。存在 L1/L2 失败的确定性 veto 不得被 AI 覆盖。缺 adapter/授权/无可用输出=REVIEW_INCOMPLETE，Rule-only/人工明确降级；freeze 读取真实证据而非仅 manifest.completed 布尔。Review 无排名，保留 operator 见执行者、judge 盲态。
- 读取真正冻结 eligible candidate，不能 glob 所有 workers（包括失败/未验收/非冻结）。同时修正普通证据引用缺失但 rounds 未触顶被判完整的情况：完整性与证据不支持分别记录；错误引用不能视为正确。区分“核验已做但拒绝”与“核验未完成”。
验收 S01–02：实际 runner Standard HTTP 模拟 server 捕获独立请求和结构化结果、错误证据被拒、断线无伪成功；no adapter 无完整 freeze；Review 不产生 rank。不是只给 run_evidence_judge 手工 fixture。

## 2. 独立专业基线（F-R02）
修改 review/baseline.py, deep.py, runner.py, evidence/ingest/checks（按真实路径）。
- 不以四个 hash 代替 baseline 内容。先从冻结 task/input manifest/rubric/pack、确定性解析/核算生成 verified_facts、expected_checks、risk_hypotheses、evidence_refs、coverage_limitations、unresolved、来源和版本；原设计需要时最多一次独立 AI baseline pass，必须是同预算内可解释调用。baseline 的 input scope 不能接触候选、真实身份、oracle，不能从候选生成“真值”。
- 冻结时机：可在 Worker 并行期间/候选进入任何评审上下文前生成，不能用 build_evidence_context 默认扫描 workers 实现 baseline。冻结 canonical 内容 hash（保留现有 schema 兼容或版本化），candidate_hash 单独绑定各 JudgeReview；基线复用按同 task/input/rubric/extractor/检查版本，不因换候选改变。缺真实输入 hash/内容不能静默空串算完整。冻结后篡改拒绝。
- 实际 baseline 示例：合成合同 C01 应付5000，账单 P001/P002 同票同合同且均已付；C05 上限5835实际6000差额165；未提供审批不能推断未审批。可用确定性计算与受控分析产生待核验事实，不读 oracle 文件。说明资料限制。
验收 S03：同一输入两组不同候选，实际内容相同、含有可核算事实/引用；server 抓 baseline 请求无候选/私有 oracle；只保存 hash 的旧实现必须失败。

## 3. 修复真实 HTTP 适配（F-R03）
重点 scripts/arena/adapters/http_api.py（上一轮未改）、review/evaluators.py、runtime/events/usage、review/budget。先完成 WP2-a atomic reserve/intent。
- OpenAI-compatible 以实际 endpoint 基地址解析 /chat/completions，不盲目重复 /v1；Anthropic-compatible 按真实 /v1/messages 与 x-api-key/anthropic-version（或已明确网关协议），正确 system/messages/max_tokens；保留可配置 provider，不把未知 provider 当已验证协议。使用合成 local server 验证请求 header/body，而非只测试返回文本。
- 按 response model、usage.prompt_tokens/completion_tokens 或 input_tokens/output_tokens（以及实际 provider 定义）读取；可信 header 辅助，缺值 observed_model=null、usage unknown/estimated（明确估算单位），不能 configured 冒充 observed；真实货币费用仅真实可追溯来源，订阅额度不虚构美元。
- 每个实际 API request（含 tool 续轮）先经过共享事务 reserve+EXTERNAL_INTENT，唯一 operation_id，stage/run/request_hash/版本/上限/授权来源。无 intent 不发送。响应落盘/校验后 durable EXTERNAL_RESULT，实际用量及 known failure/unknown；普通 http-audit 不是权威。连接断开、超时、发送后状态不明保持未知预算，不盲重试。成功 HTTP 但 JSON 无法使用也记录请求及用量，不记业务成功。
- 限制 body、响应 max+1 检查（截断拒绝而非把截断 JSON 当成功）、深度、重复键、超大数字、工具返回、总上下文 bytes；只读证据工具 get_manifest/get_anchor/read_range/get_check_result，校验 run、artifact、anchor、range/hash、visibility、调用轮次。OpenAI tool_calls 与 Anthropic tool_use/tool_result 按协议实际实现/测试。无通用 Shell、任意文件/网络；未知工具、越界、私有 oracle/身份拒绝。模型提示不能授予权限。
- 授权/egress：endpoint 与 config 绑定、仅已授权 host/path；loopback 不代表上游模型无外传，真实 Magpie 调用只能发送已批准合成资料。拒绝未授权重定向、外部明文 HTTP 凭据、URL userinfo、非预期 proxy/host；秘密不出现在日志、manifest、测试或 GitHub。保持现有授权默认不扩大。
- request budget/wall cap 按剩余时长约束每次超时，不只在调用前看逻辑计数。工具失败和非法回答不吞掉为合法空结果。
验收 S04–06：真实 local HTTP server 分别检查两种协议、tool loop、权威事件在 server 接到请求前已落盘、实际 usage/observed 缺失及提供、429/断线/非 JSON/超长/拒绝工具/无授权/重定向，实际请求计数；可无真实模型完成。不擅自新增 CLI 裁判 Adapter。

## 4. 真正 V2 候选/修订（F-R04）
修改 review/deep.py, evaluators.py, evidence/claims/groups/checks, delivery/synthesis.py, version.py, judge_packet.py。
- 从 eligible 冻结 V1 候选生成统一匿名 ClaimSnapshot，使用稳定复合 ID（public slot+finding_id 或 group_id）而非自然语言 statement 作为主键。保存原快照 hash、rubric/baseline/input hash、claim→refs/checks、coverage。原 V1 永不修改。
- 质疑按真实争议组（主体/期间/金额/单位/证据），不把所有不同 statement 当争议；Top-K 重大性规则。两个独立挑战者批量请求，各自不看对方输出，绑定 dispute_id 和具体 claim；新增反证实际核验。
- Correction 输出撤回/降低置信度/修订/新主张；合法撤回不需新证据；新主张必须有新且有效证据，并执行 L1/L2/L3/L4，而不是只判断 anchor_id 在集合且之前未用。无支持关系的新锚点不能接受。未决/拒绝/资料不足单列。
- 原子写不可变 revised snapshot V2（或 delta + 可验证 materialized projection，但必须有确定结果），实际内容 hash=新主张集 hash，绑定 old hash/修订操作/复验证据；写后按 hash 重新读取验证，权威事件引用 artifact。不能只把 correction record 的 hash 当“候选 V2”。
- 后续 judge、chief、evidence API、decision、delivery/synthesis 接收指定 snapshot id/hash，build_evidence_context 不再自动读原 worker 结果冒充修订版本；拒绝 hash 不符。已撤回/拒绝结论不得在最终报告复活，合法新增需复验才进入交付。
验收 S07：合成 V1 有错误主张 X，修正撤回 X、加入有支持的 Y；捕获真实后续 judge 请求及最终生成的 MD/JSON/Word 业务内容：没有 X、含 Y 且证据正确。对“新但无关 anchor”必须拒绝。检查 V1 字节不变、V2 hash 与实际消费一致。

## 5. 评分/仲裁实质验证（F-R05）
修改 review/evaluators.py/deep.py/baseline.py/panel.py/arbitration.py/rubric.py。
- 真正传入冻结 rubric 内容（维度、权重、范围、veto、版本）；hash 只用于绑定。严格验证必选维度、范围/有限数、未知键、理由、引用及候选/主张 ID；禁止“只一个 accuracy 数值即合法”的假完成。评分来源不由模型自己任意声明；确定性 Rule 从 actual checks 生成，不能通过给同一普通模型标 role=rule 模拟规则。
- 每个实质争议必须有唯一 dispute_id 对应 accepted/rejected/amended/unresolved、相关 claim/refs、reason 和限制；不得用 '*' 无差别裁定或未匹配位置复制全部争议。引用存在≠支持：结合 L2/3/4 与冻结规则检查；有 veto 时不可覆盖。无法判定保留 unresolved，有效少数意见关联真实争议，不把“任意引用”自动当证据支持。
- 防止恶意/畸形内层结构（错误 list item、bool、巨整数、NaN/inf、未知 role/id、缺必要 score、空理由/引用）被过滤成合法空答案；无实质冲突可显式 no_dispute，但需有判定来源。模型输出只作待核实建议。
- Deep completion 必须绑定实际必要 stage 和可读取 artifact/hash；区分“评审过程已完成但有未决”与“必选裁判缺失”；交付不使用未决事实冒充确定结论。原 synthesis 必选步骤真实执行，不以注释 Stage9 代替。
- 预算计划保持原默认11逻辑/12上限、Top-K5、两挑战/一修正、1800s、并发4。按实际 worker/独立 baseline/挑战/修正/AI评审/Chief/合成枚举，确定性工作不冒充 API；复用 Standard/Deep 必要判断，Chief 可按冻结 rubric 兼任最终必要 AI 仲裁角色但不能伪造独立角色，明确独立上下文与职责。若完整计划无法在批准额度内执行，预检显示所需及不足，明确 BLOCKED/需要预算裁定；不静默多调或绕过必要阶段，也不为凑11数字省略需求。
验收 S08–09：非法分数/缺维度/通配拒绝、无关锚点不得裁决、错多数/对少数、完整 Deep 最终真实合成；捕获 rubric 实际内容及 V2 hash。保留真实模型未验标签。
