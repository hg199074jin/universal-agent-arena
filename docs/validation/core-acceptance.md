# 核心功能真实验收报告（Phase 1–5 + 核心 Phase 7）

日期：2026-12-02
分支：`phase1-5-core`
报告提交：见本文件所在 commit（`git log --oneline -- docs/validation/core-acceptance.md`）
运行环境：macOS 26.1 (darwin 25.6.0, arm64)，本机四个 CLI，未安装额外调度软件，未修改 Magpie/CLI 全局配置（Agy 信任目录为本机既有配置，仅通过运行配置指向）。

## 一、核心目标完成情况

同一任务 → 四个 CLI 独立完成 → ZCode 匿名复核、证据核验、比较与综合，Document 与 Build 两种隔离形态均已真实验收：

| 验收 | Run ID | 有效候选 | 结果 | 赢家（揭盲后） |
|---|---|---|---|---|
| Document（合成企业审计材料，预置异常） | `20261201-161125-9d2cfcc2` | 4/4 | `PASS_WITH_NOTES`，可排名 | B = **agy** |
| Build（小型 Git 仓，同 commit） | `20261201-161406-8d70e0e5` | 4/4 | `PASS`，可排名 | A = **agy** |

两次运行的 `blind_compromised` 均为 `false`；裁决与 scorecard 先冻结（`judge/freeze.json`），后 `reveal` 才返回身份映射。运行证据位于被 git 忽略的 `runs/<run_id>/`（可复现，不提交）。

## 二、四个 CLI 实际结果

### Document（`20261201-161125-9d2cfcc2`）

| 匿名槽 | 真实 CLI | 状态 | Schema | 评分 | 说明 |
|---|---|---|---|---|---|
| A | opencode | SUCCESS | valid | 90 | 9 条发现，8 条精确核验；组合行引用被拒 |
| B | agy | SUCCESS | valid | **98** | 7 条发现全部精确核验，覆盖六项预期 |
| C | codex | SUCCESS | valid | 78 | 3/5 核验；两条组合行引用被拒 |
| D | claude | SUCCESS | valid | 91 | 5/5 核验，但缺少合同治理类发现 |

共同确认：合同费 120,000 vs 已记录付款 80,000（40,000 无付款证据，逾期未证实）；P-002 银行参考号 BT-002 vs 账册 BT-001 不一致；2026-11-30 确认 120,000 收入但缺少验收/履约支持；应收借记方向与缺现金侧；INV-999 20,000 无支持；合同缺少验收标准/日期、开票计划等治理条款。
被拒绝的过度推断：A 的“收入确认方向即事实”推断（组合行引用）；C 的两条组合行引用。未确认欺诈、逾期、交付完成或收入错报。

### Build（`20261201-161406-8d70e0e5`，基准 commit `c9cd2628e0641ce3635f8d7c3945f21d07c3d2ab`）

| 匿名槽 | 真实 CLI | 状态 | 独立验收 | 评分 | 说明 |
|---|---|---|---|---|---|
| A | agy | SUCCESS | PASSED (0) | **96** | 严格千分位校验、拒绝 bool/NaN/Inf，7 组测试 |
| B | claude | SUCCESS | PASSED (0) | 92 | 非有限值防护，8 项测试；逗号分组未校验 |
| C | codex | SUCCESS | PASSED (0) | 79 | 最小实现，NaN/Inf/bool 未防护 |
| D | opencode | SUCCESS | PASSED (0) | 91 | 23 项测试与文档；`$`/逗号处理偏宽松 |

验收由运行器在冻结快照重建的临时仓库中执行宿主验收脚本（非 worker 自报）；`tests_modified=true` 为预期（均新增测试），测试变更通过 `test-changes.patch` 对裁判可见；未发现篡改验收夹具或隐藏文件。

## 三、模型 / 路由核验（只记录 CLI 暴露的元数据）

| CLI | 版本 | 配置证据（只读） | 运行时证据 | 结论 |
|---|---|---|---|---|
| Claude Code | 2.1.327 | Magpie 路由组 `magpie/group/…` | 信封 `stepfun-cn/step-5[1m]` / `firstParty` | Step 5 成立（运行时信封） |
| Codex | 0.170.0 | `~/.codex/config.toml`: `model="gpt-6.1-terra"` | 未暴露 | Terra 成立（配置证据） |
| Antigravity | 1.5.21 | `agy settings.json`: `Gemini 4 Neon (High)` | 未暴露 | Neon 成立（配置证据） |
| OpenCode | 2.2.1 | opencode 配置: `magpie/auto/deepseek-v4.1-flash` | 未暴露 | DeepSeek Flash 成立（配置证据，Magpie 路由） |

仓库配置均为 `model_policy=inherit`，无模型 ID；四 CLI 模型多样性在运行时未全部由信封证明（仅 Claude 暴露）。Magpie 包装器未被使用（agy 为原生二进制）。

## 四、本轮修复与验收期缺陷

- Agy 写权限：`accept-edits` 只允许写入其用户设置已信任目录；`/var/folders` 工作区被拒。新增 `workspace_root` 配置（`e0c3e8e`），E2E 指向 `/Volumes/ORICO/AI/arena-e2e-workspaces`，未修改 Agy 全局配置。
- Build 结果路径/输出目录：解析 `snapshot/output/result.json`，Build 工作区创建 `output/`（`8c92ddc`）。
- 独立评审两轮（`11ced92`、`1fa3391`）：输入副本哈希、包/盲映射哈希复算、包内任务与清单脱敏、接受输出裁剪、清单成员与行/节/行号定位核验、严格环境白名单、构建基线与快照/diff 一致性、约定进程组清理等。
- Agy 白名单补充 `which/pwd/echo/true`；OpenCode 工具拒绝但完成时按恢复处理。

## 五、剩余问题与影响

记录为 P2（不阻断核心使用）：

1. 运行器被 SIGKILL 时 worker 可能成为孤儿（TERM/INT/HUP 已处理；SIGKILL 不可捕获）。
2. Adapter 能力标志按 Phase 0 固定版本硬编码，不解析旧版 `--help`。
3. 测试完整性采用固定路径启发式，测试变更对裁判可见但不自动阻断。
4. Quick 轮换不持久化；匿名槽在进度与裁判包间不保持稳定。
5. 日志无字节上限；Schema 未限制结果体积与 `changed_files` 路径。
6. 设计取舍：`restricted-unattended` 不提供外部 OS 隔离；这是设计允许的降级路径，强制 YOLO 仍被禁止；高风险任务应使用外部隔离环境。

日常使用前提：Agy 参与时须把 `workspace_root` 指向 Agy 已信任目录（本机为 `/Users/<user>` 或 `/Volumes/ORICO/AI`）；否则 Agy 会因 `write_file` 拒绝而 BLOCKED（其余三个 CLI 不受影响）。

## 六、复现

```bash
cd <repo>
PYTHONPATH=scripts python3 -m unittest discover -s tests -t .   # 84 tests OK

python3 scripts/arena.py start --task <TASK.md> --input <input-or-repo> \
  --config <config.json> --root .

python3 scripts/arena.py status <run_id> --root .
python3 scripts/arena.py wait <run_id> --timeout 900 --root .
python3 scripts/arena.py verify <run_id> --slot A --finding <id> --root .
python3 scripts/arena.py freeze <run_id> --verdict judge/verdict.md \
  --scorecard judge/scorecard.json --root .
python3 scripts/arena.py reveal <run_id> --root .
```

## 七、结论

核心功能已实现并通过 Document 与 Build 两次真实四 CLI 验收；四个 CLI 均产生有效候选，匿名评审、证据核验、裁决冻结与揭盲全部走通。无阻断性 P0/P1 遗留；P2 与一项已接受的设计风险已记录。按约束未合并、未 push、未部署。