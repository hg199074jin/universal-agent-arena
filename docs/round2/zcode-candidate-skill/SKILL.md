---
name: adaptive-cascade-runner
description: >
  ZCode 候选工作流（待复核，暂未正式启用）：将可确定性验收的多步代码修复、数据清洗或审计核对任务，
  委托给 Universal Agent Arena 中的薄 Cascade 控制器，从 C0 低成本免费模型启动，
  仅在独立外部验收不通过时按 HandoffPacket 继承已有成果升级至 C1，彻底避免主 Agent 长上下文编排税。
---

# Adaptive Cascade Runner（候选 Skill — 待复核）

## 触发条件
- 任务具备明确的交付物与**可独立运行的确定性验收脚本**（文件存在、JSON Schema、数字勾稽、测试退出码）。
- 任务允许在隔离工作区由 `workbuddy/deepseek-v4.1-flash`（C0）率先尝试，失败后再升级 `zhipu/glm-5.3-flash:max`（C1）。

## 严禁触发边界
- 包含未经脱敏的真实审计客户资料且无已批准合规渠道时，**严禁调用**（由控制器返回 `BLOCKED`）。
- 禁止调用 `C3`（`stepfun/step-5`、`yundu`、`aihubmix`、`grok`）或越权修改外部验收脚本。
- 简单单轮问答无需调用本 Skill。

## 执行步骤
1. 在隔离任务目录准备输入文件与 `spec.json`（指定 `verifier_script`、`acceptance_criteria`、`max_tier: "C1"` 与 `max_budget_units`）。
2. 通过环境变量传入受限 Magpie Gateway Key（严禁硬编码到命令参数或仓库文件），调用 Arena Cascade 入口：
   ```powershell
   $env:PYTHONPATH = "E:\Zcode\universal-agent-arena-cascade\scripts"
   $env:PYTHONUTF8 = "1"
   python "E:\Zcode\universal-agent-arena-cascade\scripts\arena.py" cascade run --spec <spec.json>
   ```
3. 若执行中断，附加 `--resume` 从 `.cascade/ledger.jsonl` 与 `state.json` 恢复。

## 验证与交付标准
- 仅当返回 JSON 中 `"status": "PASS"` 时判定完成；若返回 `BLOCKED` / `NEEDS_APPROVAL` / `BUDGET_EXCEEDED`，立即停止升级并向用户如实报告状态、已完成成果与具体缺口。
- ZCode 主会话仅汇报 `.cascade/ledger.jsonl` 摘要、最终产物路径与外部核验结论，不重跑已通过的子步骤。
