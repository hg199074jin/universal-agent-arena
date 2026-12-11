---
name: adaptive-cascade-runner
description: >
  ZCode 候选工作流（待第三轮独立评审通过后启用）：将可确定性验收的多步代码修复、数据清洗或审计核对任务，
  委托给 Universal Agent Arena 中的薄 Cascade 控制器，从 C0 低成本免费模型启动，
  仅在独立外部验收不通过时按 HandoffPacket 继承已有成果升级至 C1，避免主 Agent 长上下文编排税。
---

# Adaptive Cascade Runner（跨平台候选 Skill — 待复核）

## 触发条件
- 用户的自然语言需求具备明确交付物，且可由**独立确定性验收脚本**自动核验（文件存在性、JSON Schema、勾稽平衡、单测退出码）。
- 适合由 `C0`（`workbuddy/deepseek-v4.1-flash` / `zhipu/glm-5.3-flash`）率先执行，仅在外部验收未通过时按 `HandoffPacket` 升级至 `C1`（`zhipu/glm-5.3-flash:max` 等）。

## 严禁触发边界
- 包含未经脱敏的真实审计客户资料且无已批准合规渠道时，**严禁执行**（须在 `spec.json` 标记 `"sensitive_audit": true`，控制器自动返回 `BLOCKED`）。
- 禁止自动路由或调用 `C3`（`stepfun/step-5`、`yundu`、`aihubmix`、`grok`）或越权修改外部验收脚本。
- 简单单轮问答无需调用本 Skill。

## 宿主自然语言工作流（用户无需手写 `spec.json` 或 Python 命令）
当用户用自然语言描述任务时，ZCode / 宿主 Agent 负责完成全部胶水编排：
1. **定位项目根目录 `ARENA_CASCADE_ROOT`**（禁止硬编码平台绝对路径）：
   - 优先读取环境变量 `ARENA_CASCADE_ROOT`；
   - 否则从当前工作目录向上查找包含 `scripts/arena.py` 与 `scripts/arena/cascade/controller.py` 的目录；
   - 否则检查本机常见同级仓库目录（如 `../universal-agent-arena-cascade`、`$HOME/Projects/universal-agent-arena-cascade` 或 `/Volumes/ORICO/Projects/universal-agent-arena-cascade`）。
2. **生成隔离任务夹具**：在临时目录（`mktemp -d`）创建隔离 `workspace/`、独立只读 `verifier.py`（必须位于 `workspace/` 之外）与 `spec.json`（默认 `max_tier: "C1"`、`max_budget_units: 2.0`）。
3. **加载受限 Gateway Key（严禁写入仓库或明文打印）**：
   - macOS：优先从 Keychain（`security find-generic-password -a "$USER" -s "arena-cascade-mac-key" -w`，或由 `~/.config/arena-cascade/config.json` 中 `keychain_service` 自动读取）或环境变量 `MAGPIE_CASCADE_KEY` 获取；
   - Windows：由调用环境注入 `$env:MAGPIE_CASCADE_KEY`（或外部受限 `.env`）。
4. **跨平台调用控制器**：
   - macOS / Linux (`zsh` / `bash`)：
     ```bash
     PYTHONUTF8=1 python3 "$ARENA_CASCADE_ROOT/scripts/arena.py" cascade run \
       --spec "$TMP_DIR/spec.json"
     ```
   - Windows (`PowerShell`)：
     ```powershell
     $env:PYTHONUTF8 = "1"
     python "$env:ARENA_CASCADE_ROOT\scripts\arena.py" cascade run `
       --spec "$TMP_DIR\spec.json"
     ```
5. **中断恢复**：若执行被中断或超时，附加 `--resume` 从 `.cascade/ledger.jsonl` 与 `state.json` 断点续接：
   ```bash
   PYTHONUTF8=1 python3 "$ARENA_CASCADE_ROOT/scripts/arena.py" cascade run \
     --spec "$TMP_DIR/spec.json" --resume
   ```

## 验证与交付标准
- 仅当返回 JSON 中 `"status": "PASS"` 时判定完成；若返回 `BLOCKED` / `NEEDS_APPROVAL` / `BUDGET_EXCEEDED`，立即停止升级并向用户如实报告状态、已完成成果与具体缺口。
- ZCode 主会话仅汇报 `.cascade/ledger.jsonl` 摘要、最终产物路径与外部核验结论，不重跑已通过的子步骤。
