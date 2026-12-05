# 11 已确定的指标与 Web 最小契约（WP3/WP4）

## 1. 映射主键与完整评价
在 benchmark/mappings.py _mapping_id/propose_mapping/active_projection、track.py create_trial/link_trial_run、aggregation.py evaluate/resolve_oracle_points 修改现有实现，不新建第二个映射库。
新 evaluation_key = (cohort,track_id,track_version,trial_id,arm,case_id,case_version,oracle_version,run_id,attempt_id,candidate_id,rule_hash)。production 没有 trial/oracle 时相应字段 null，不能用缺字段记录冒充 controlled。mapping_id=sha256(canonical({evaluation_key,point_id OR false_claim_id,claim_group_ids:sorted(unique(ids))}))；稳定逻辑 ID（可用完整 hash），同一 mapping 的 confirm/reject/supersede 追加 version。原 _mapping_id 漏 candidate/attempt，必须 RED：同一个 trial 两候选同 point 均可提出、确认且各自保留。一个 point 多 claim 支持允许多个 mapping，但评测时同 evaluation 内按 point 去重；同 claim 聚合多点按预冻结规则计。拒绝某 mapping 只表示映射不成立，不自动产生 FP；确认 false_claim_id 才计冻结错误主张单位。历史缺关联的记录保留 LEGACY_UNVERIFIED、不能猜 candidate 或批量重写事件。
Evaluation 持久记录通过现有 trial stream/权威映射流扩展（建议 EVALUATION_COMPLETED 事件，注册幂等及 schema/兼容性）：evaluation_key、oracle_hash、candidate_snapshot_hash、expected_claim_ids、reviewed_claim_ids、confirmed_point_ids、confirmed_false_claim_ids、pending_ids、completion_actor/channel、status、reason。complete 只能由明确的完成动作产生，验证该评价规定的主张/真值覆盖全部处理，无待核对；空候选也可显式 complete；有一条 confirmed/rejected 不等于 complete。真实 oracle 由人工确认，合成 fixture 的测试 oracle 标 synthetic。
参考纯评分函数：
```python
def score(evaluation, oracle, active_mappings):
    if oracle is None: return unavailable("no_oracle")
    if evaluation.status != "complete": return unavailable("pending")
    relevant = [m for m in active_mappings if m.evaluation_key == evaluation.key]
    tp = {m.point_id for m in relevant if m.confirmed_and_supported} & oracle.points
    fp = {m.false_claim_id for m in relevant if m.confirmed_false_claim}
    fn = oracle.points - tp
    return {"tp":len(tp),"fp":len(fp),"fn":len(fn),
            "precision":ratio(len(tp),len(tp)+len(fp)),
            "recall":ratio(len(tp),len(oracle.points))}
```
ratio(x,0)=null/N/A。oracle=None 与已确认空 oracle（空集合）不同。unknown/unresolved/ambiguous 显示覆盖率；外部未知费用 null，不是0。禁止用全局 confirmed_oracle_points 给多个试验评分。拒绝/撤回真值历史保留、当前 active 过滤/标 stale。
从真实 catalog 和 trial link/权威事件生成 facts，显式按 cohort membership 和 scope 过滤，失败/取消/超时/缺席均保留在该粒度分母。evaluate(root,cohort,scope) 返回 {"metric_definition_version":新版本,"cohort":...,"counts":{runs,attempts,trials,evaluations,completed_evaluations,failed,unknown},"quality":{tp,fp,fn,precision,recall,coverage},"profiles":[...],"leaderboard":[...],"trends":[...],"limitations":[...]}；兼容旧 CLI 顶层字段但值来自同一真实聚合。每 trial 算后微平均 sum TP/FP/FN（分母0 null）；宏平均如展示仅完整可评单元并标样本数。profiles 以 config_fingerprint+family/race/rule/track version 为比较键，真实 eligible rank、failed/attempts、评测覆盖及 unknown cost，低样本不排名。trend 按同键+week 真分桶。backup.export_report、CLI history、Web history 三者必须调用同一 evaluate，脱敏 alias 后数值完全相同。scope 仅授权 Run 数据，不把全量统计给 scoped A。

## 2. 三臂输入、适配与输出
comparison.run_three_arms 现有 root/task/source/v1_root 参数可兼容；新增明确 spec（case/oracle/version/hash, rule/rubric, arm configs, budget, mode synthetic/real, repeats, v1 SHA）。删除生产默认 /bin/true。synthetic 需显式有效 fake CLI+judge（拼写以项目实际为准），real 需现有授权配置。V1 固定完整2a441d38d054b4cfac9c5445514cae7ab7e48e9b，先核验历史 CLI --help、clean HEAD；不改 V1 历史。各臂使用不同临时 root/相同输入 bytes/hash；V1 用其自身脚本 start/status/wait/freeze（按原实际命令及匿名 host judge 流程），绝不调用 V3 wait；V1 raw artifact/状态 preserved。正常业务终态后提取实际 claim/delivery，而非只返回 AWAITING_JUDGE。V1 如旧协议不产 delivery version，可将冻结 verdict+业务 result 正规化为同评价格式，明确旧版支持范围，不虚构交付。V3 走完整实现，Direct 不冒充赛马。标准输出每臂：
```json
{"arm":"v3","run_id":"actual","code_sha":"actual","input_hash":"actual","candidate_or_delivery_hash":"actual","business_status":"COMPLETE","evaluation":{"status":"complete","tp":3,"fp":0,"fn":0,"precision":1.0,"recall":1.0},"usage":{"cost_status":"unknown","cost_usd":null},"raw_artifact_refs":[]}
```
这是示意不是实测。真实失败/阻断保留该 arm 状态及原因；不生成无依据指标。独立合成 oracle/真人评价消费标准化成果，持久 trial 与 evaluation，再由同一 aggregation 报告。合成三臂必须真实使用三条程序路径，不以三个静态 JSON 冒充。

## 3. Web 契约：保留现有路由，补明确模式
复用现有 web/app.py、auth.py、app.js、index.html/style.css。下表以 /api/v1 为前缀，现有路由字段可兼容；若增加/改变 API，更新 api-contract.md 和全部调用方。资源与操作授权先于读/写，错误统一 {error_code,message}，版本冲突409，缺必要字段422，scope不符403。所有关键 mutation 使用 expected_version（Run权威seq）与 idempotency_key；创建/导入使用独立资源 key/内容hash；只读 preview 无副作用。只读 scope 不能自授写；full operator 也按合法授权。

| 操作 | 请求/返回最小语义 | UI 验收 |
|---|---|---|
| GET /runs/{id}/claims（沿用已有对应端点） | snapshot_sha256、claims[{claim_id,statement,amount_decimal,refs,checks,status,decision_version}] | 选择主张、显示正文，不是只有编号 |
| GET run-scoped artifact preview（建议 /runs/{id}/artifacts/{artifact_id}/preview） | anchor_id/范围；返回 locator_payload/excerpt_or_value/content_hash/coverage | 点击真实证据定位，跨Run同ID不混 |
| GET /runs/{id}/review | dispute、judge意见、L1–4理由/refs、当前snapshot/version | 右栏反证与复核 |
| POST /runs/{id}/decisions（核实现有路由） | claim_id,snapshot_sha256,decision_type,reason,base_version,expected_version,idempotency_key；返回 decision/version/new_seq | 授权改判，旧交付stale，失败刷新 |
| POST /packs mode=preview | pack_id/version/pack_bytes_base64/source_ref；返回 normalized_manifest,pack_hash,permissions,warnings,confirm_token | 文件选择、权限内容预览 |
| POST /packs mode=confirm | 同 payload/hash + confirm_token + idempotency_key；验证 token/session/hash/TTL/权限 | 确认导入；错误无半成品，成功用于任务 |
| POST /runs/{id}/deliver mode=preview | strategy + snapshot/version；返回实际文档草稿/限制，无新版本 | Winner/Fusion真实预览 |
| POST /runs/{id}/deliver mode=execute | strategy,delivery_id,snapshot_sha256,expected_version,idempotency_key；返回真实 version/state/artifact refs | 显示实际正文、版本、状态 |
| POST /runs/{id}/exports | delivery_id,requested_version,format,expected_version,idempotency_key；返回实际 artifact id/hash/render_status | 选v2而非v10，获取真实导出 |
| GET run-scoped download | 授权 artifact ID、hash/范围、正确 content-disposition | 下载后独立解析业务内容 |
| GET /history/metrics | authorized scope→真实聚合 production/track | 展示实际画像/分母、趋势、低样本/未知 |
| GET /agents | 安全生效配置、能力探测与真实 observed 状态 | 不显示 secret，不虚构 |
| Build apply/approve | 后端403 CLI_ONLY，即使手工HTTP；plan/preview为真实binding | 只能查看，不修改目标仓库 |

表中新增 URI 是明确推荐契约；若仓库实际既有同义 endpoint，用它并写 API 对应表，不能保留两个不同业务实现。确认 token 是服务器生成并绑定实例、会话、内容hash、权限、有效期的一次性确认，不等于任意 authorization_ref 字符串。Pack 未验收前硬禁 API；导入原子暂存与事件注册、路径/类型白名单、hash核验，正常启用需通过 S20–21。Document execute 和 export 由已明确授权写 scope 实际允许，不将所有写操作关掉冒充安全。
### 前端具体接线
renderEvidence：左 list(button) 保存 selectedClaimId/snapshot；click→调用 run-scoped preview 与 review→中/右 DOM 更新→显示真实原文、金额、check理由；人工按钮通过真实 API，禁用仅作体验，后端强制；成功刷新 seq/版本，失败显示409/403等原因。取消/路由切换 abort/close 旧 EventSource；安全 textContent。
renderDelivery：真实 preview、strategy选择、确认execute、状态/版本选择、导出及下载按钮；导出使用实际所选数字版本和 hash。renderPacks：本地文件选择→preview→用户确认→confirm→列表刷新→选 Pack 创建任务；renderHistory/Agents 真实结构化数据及来源。响应 schema 与前端测试使用真实 endpoint；不能用 fixture 手工塞 DOM 代替。保留中文窄屏/键盘/空状态及原防XSS门禁。
