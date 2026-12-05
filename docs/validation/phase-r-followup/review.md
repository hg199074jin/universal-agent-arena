# Phase R follow-up 独立终审记录

状态：**PENDING**（最终代码 SHA 冻结后执行；结论由独立 reviewer 填写/确认，不由
主开发 Agent 代写）

## 审查输入

- 原 50 项：`docs/validation/phase-r/08-acceptance-matrix.md`、原 ADR-R01–03
- 本包 28 项：`docs/validation/phase-r-followup/08-acceptance-proof.md`
- 竖切片/契约：`09-owner-self-review.md`、`10-core-contracts.md`、
  `11-data-web-contracts.md`、`12-vertical-slices-and-golden-output.md`
- 台账：`proof-ledger.json`、`progress.md`、`acceptance-evidence.md`、
  `red-green.md`、`v11-full-chain-and-final-review.md`
- 合成真值（仅 reviewer/外部评分者）：ORACLE O1/O2/O3、FP-X1/FP-X2；
  不进入 worker/裁判上下文
- 最终代码 SHA：本记录所在报告的父提交（提交后回填；报告提交只改文档）

## 必查重点

1. 每个 S 项按实际输出抽查，不以测试数/哈希/函数存在/HTTP 200/DOM 字符串代替。
2. F-R01–F-R16（含 F-R05a）闭合；原 50 项回归仍有效。
3. S26：生产 runner 的 Standard/Deep 真实 local server；V2 被 judge 请求实际
   消费；5000/165 独立复算；C02/未审批断言未复活；三臂含真实 V1；同一 run 浏览器。
4. S27：Office 文件真实解析/渲染；真实 HTTP/Windows/人工逐项外部阻断是否具体。
5. 安全/权限/预算/CAS/intent/旧版本/路径遍历/凭据不泄露。
6. Rediscover：不只看末次补丁；检查生产调用者、失败路径、历史未完成项。
7. 最终代码 SHA 后是否只允许报告提交；若有运行代码改动，补审差异并复跑。

## Reviewer 记录

（待独立 reviewer 填写：reviewer 标识/模型、审查 SHA、P0/P1/P2 列表、逐项
S01–S28/F-R 抽查结果、实际命令与输出、最终 verdict `PASS`/`NEEDS_REVISION`/
`FAILED`。主 Agent 不得预填 PASS。）
