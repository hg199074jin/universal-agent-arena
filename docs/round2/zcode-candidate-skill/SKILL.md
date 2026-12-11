---
name: adaptive-cascade-runner
description: >
  ZCode 候选工作流（待第三轮独立评审通过并解除 release-gate.json 后启用）：将可确定性验收的多步代码修复、数据清洗或审计核对任务，
  委托给 Universal Agent Arena 中的薄 Cascade 控制器，从 C0 低成本免费模型启动，
  仅在独立外部验收不通过时按 HandoffPacket 继承已有成果升级至 C1，避免主 Agent 长上下文编排税。
---

# Adaptive Cascade Runner（跨平台候选 Skill — 待独立评审）

## 触发条件
- 用户的自然语言需求具备明确交付物，且可由**独立确定性验收脚本**自动核验（文件存在性、JSON Schema、勾稽平衡、单测退出码）。
- 适合由 `C0`（`workbuddy/deepseek-v4.1-flash` / `zhipu/glm-5.3-flash`）率先执行，仅在外部验收未通过时按 `HandoffPacket` 升级至 `C1`（`zhipu/glm-5.3-flash:max` 等）。

## 严禁触发边界（默认安全失败 / Fail-Closed）
- **未分类或真实审计客户资料默认阻断**：`spec.json` 未显式声明 `"data_classification": "public_synthetic"`（或 `"internal_non_sensitive"`）且 `"sensitive_audit": false` 时，控制器默认按敏感资料处理并返回 `BLOCKED`（零模型调用）。
- **C2/C3 默认关闭**：未经独立外部授权文件（`approval_grants_file`）验证且未在 `spec.json` 显式授权时，禁止调用 `C2`（`zhipu/glm-5.4`）与 `C3`（`stepfun/step-5`、`yundu`、`aihubmix`、`grok`）。
- 禁止执行 Agent 修改本地 `~/.config/arena-cascade/config.json` 或外部验收脚本。
- 简单单轮问答无需调用本 Skill。

## 宿主自然语言工作流（用户无需手写 `spec.json` 或 Python 命令）
当用户用自然语言描述任务时，ZCode / 宿主 Agent 负责完成全部胶水编排：
1. **定位内置稳定根目录 `ARENA_CASCADE_ROOT`**（优先内置系统盘，避免依赖外置硬盘挂载状态）：
   - 优先读取环境变量 `ARENA_CASCADE_ROOT`（若目录不存在或关键脚本缺失，立即报错退出，不得静默回退）；
   - 否则从当前工作目录向上查找包含 `scripts/arena.py` 与 `scripts/arena/cascade/controller.py` 的目录；
   - 否则依次检查内置稳定路径 `$HOME/Projects/universal-agent-arena-cascade-r3`、`$HOME/Projects/universal-agent-arena-cascade`，最后才检查外置开发目录（如 `/Volumes/ORICO/Projects/universal-agent-arena-cascade`；若 `/Volumes/ORICO` 未挂载则显式提示外置卷离线）。
2. **生成隔离任务夹具**：在临时目录（`mktemp -d`）创建隔离 `workspace/`、独立只读 `verifier.py`（位于 `workspace/` 之外，且必须输出严格布尔值 `"passed": true|false`）与 `spec.json`（显式声明 `data_classification`、`sensitive_audit`、`max_tier: "C1"`、`max_total_tokens: 200000` 与 `max_budget_by_unit`）。
3. **安全获取受限 Gateway Key（严禁写入仓库或冗余明文 `.env`）**：
   - macOS：从 Keychain（`arena-cascade-mac-key`，由 `~/.config/arena-cascade/config.json` 的 `keychain_service` 自动读取）获取，不保留重复明文 `.env`；
   - Windows：由调用环境注入受限 `$env:MAGPIE_CASCADE_KEY`。
4. **跨平台调用控制器**：
   - macOS / Linux (`zsh` / `bash`)：
     ```bash
     PYTHONUTF8=1 python3 "$ARENA_CASCADE_ROOT/scripts/arena.py" cascade run \
       --spec "$TMP_DIR/spec.json" \
       --config "$HOME/.config/arena-cascade/config.json"
     ```
   - Windows (`PowerShell`)：
     ```powershell
     $env:PYTHONUTF8 = "1"
     python "$env:ARENA_CASCADE_ROOT\scripts\arena.py" cascade run `
       --spec "$TMP_DIR\spec.json" `
       --config "$env:USERPROFILE\.config\arena-cascade\config.json"
     ```
   *(注：显式传入 `--config` 若路径不存在或校验失败，控制器会直接报错中止，绝不静默降级为不受控默认配置。)*
5. **中断恢复**：若执行被中断或超时，附加 `--resume` 从 `.cascade/ledger.jsonl` 与 `state.json` 断点续接（控制器会校验 `task_spec_hash` 与已验收产物 SHA-256，防止篡改）：
   ```bash
   PYTHONUTF8=1 python3 "$ARENA_CASCADE_ROOT/scripts/arena.py" cascade run \
     --spec "$TMP_DIR/spec.json" \
     --config "$HOME/.config/arena-cascade/config.json" --resume
   ```

## 验证与交付标准
- 仅当返回 JSON 中 `"status": "PASS"` 时判定完成；若返回 `BLOCKED` / `NEEDS_APPROVAL` / `BUDGET_EXCEEDED` / `ISOLATION_ERROR` / `VERIFIER_ERROR`，立即停止升级并向用户如实报告状态、分单位消费账本（`spent_by_unit`、`spent_tokens_total`）与具体缺口。
- ZCode 主会话仅汇报 `.cascade/ledger.jsonl` 摘要、最终产物路径与外部核验结论，不重跑已通过的子步骤。
