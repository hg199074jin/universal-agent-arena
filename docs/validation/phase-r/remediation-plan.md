# Phase R 文件级整改计划

## R1（R01–R03）
- R01 权威源：runtime/{events,lifecycle,recovery}.py、runner.py、manifest.py、storage/{catalog,projection}.py、
  benchmark/backup.py；先复现 manifest 假状态/删除/artifact 缺失调用真实 CLI，RED 后按需修 manifest 视图绑定 seq/hash。
- R02 原子写：web/app.py `_check_version`/create_key、runtime/events.py、delivery/version.py；
  mutation 强制 expected_version + idempotency 作用域；权限先于幂等读取；RED：缺版本 422/版本漂移 409/同 key 异 payload 409/跨会话不泄露。
- R03 Build Apply：delivery/build_apply.py、web/app.py；Web approve/apply 后端硬拒绝（CLI_ONLY 错误码）；
  plan 必须真实 diff/HEAD/hash；RED：Web 直接请求 approve/apply → 402/403 CLI_ONLY。

## R2（R04–R09）
- R04：已完成 fail-closed；R07 接真实 evaluator。
- R07 HTTP：adapters/http_api.py 协议适配、EXTERNAL_INTENT/RESULT、usage observed/configured/unknown、只读工具 allowlist；
  用本地协议测试 server 捕获请求（不调用真实模型）。
- R05 baseline：从 task/input/checks/rubric 生成，候选进入前冻结；RED：不同候选同基线 hash。
- R06 Review：真实 run config、findings[].evidence_refs 嵌套、Rule 否决不可覆盖。
- R08 Deep：challenge 真实反证 refs、修正需新证据、仲裁 accepted/rejected/amended/unresolved。
- R09 预算：逻辑/API/CLI/tool/token/cost/wall 分列；共享账本跨进程；RED 并发抢额度。

## R3（R10–R12）
- R10 映射：Mapping 事件（PROPOSED/CONFIRMED/REJECTED）、复合 ID、CLI/Web 待核对表、合成 E2E。
- R11 聚合：新建 benchmark/aggregation.py 统一 Core；TP∩oracle、FN 完整评测、pending、tombstone 过滤、
  趋势真实分桶；Web/CLI/export 同源。
- R12 三臂：benchmark/{harness,baselines}，Arm A Direct / B V1 worktree / C V3，条件 skip 改结构化检测。

## R4（R13–R17）
- R13 `arena web --run RUN_ID` 授权码 scope；列表/详情/SSE 一致权限。
- R14 Pack 导入：尺寸/路径/schema/hash 绑定、硬禁用开关；负例矩阵。
- R15 证据中心三栏（claims→anchors→checks/decisions），run-scoped artifact 预览。
- R16 交付页 preview/execute/export/下载（Document）+ Build 只读。
- R17 Agent 生效配置/模板实际 start/历史真实指标。

## R5（R18–R19）
- R18 tests/browser/ Playwright 工程（fixtures/start/cleanup/DOM 断言）；环境不可用则 BLOCKED。
- R19 Office/真实模型/Windows 分项：工程完成，外部执行分项 BLOCKED。

## R6（R20）
- 最终冻结 SHA 独立终审、全量回归、文档统一、release 交接。
