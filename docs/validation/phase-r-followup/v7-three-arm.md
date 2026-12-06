# V7 · 三臂真实比较（S18–S19）运行说明

本文件是实装后的**精确命令**。三臂 = A（V3 `direct`）、B（**真实 V1 原生
CLI**，固定 full SHA 的 detached worktree）、C（V3 `hybrid`）。三臂各自独立 root，
同一冻结任务/输入/oracle；B 用自己的 `start/wait/freeze/reveal`，不使用 `v3_wait`。

## 1. 前置条件

- 在本仓库（worktree 亦可）根目录执行；`git` 可用且包含 V1 基线
  `2a441d38d054b4cfac9c5445514cae7ab7e48e9b`。
- 不需要任何模型授权：S18–S19 使用**显式测试 Worker/Judge**（见 §4），
  报告每个样本都标 `synthetic: true`。

检查基线是否存在：

```sh
git cat-file -t 2a441d38d054b4cfac9c5445514cae7ab7e48e9b   # 期望输出 commit
```

## 2. 直接运行（示例 spec 已入库）

```sh
python3 scripts/arena.py compare run \
  --spec docs/validation/phase-r-followup/v7-comparison-spec.json \
  --root <TMP>/v7-comparison \
  --v1-worktree <TMP>/v7-v1
```

- `--root`：本次比较的工作目录（每臂 `arm-<trial>/`、评分 root `scoring/`、报告
  `comparison-<id>.json`）。同一 id 的报告**永不覆盖**。
- `--v1-worktree`：自动 `git worktree add --detach <path> <v1_sha>`；V1 树只读不改。
  已有干净 V1 worktree 时改用 `--v1-root <path>`。
- 加 `--json` 打印完整报告；退出码：全部臂冻结成功 = 0，任一臂 BLOCKED/失败 = 3，
  spec/环境错误 = 2。

实跑输出（2026-12-05，本机）：

```
summary: {"arms": 3, "arm_names": ["A","B","C"], "frozen": 3, "blocked": 0,
          "failed": 0, "degradation": "C-r1 recall 0.250 is below A-r1 recall 1.000",
          "metric_definition_version": "1.2"}
A-r1 v3-direct  AWAITING_JUDGE frozen=true  tp=2 fp=0 fn=0 recall=1.0
B-r1 v1         AWAITING_JUDGE frozen=true  tp=2 fp=0 fn=0 recall=1.0
C-r1 v3-hybrid  AWAITING_JUDGE frozen=true  tp=1 fp=1 fn=3 recall=0.25
v1: head=2a441d38d054b4cfac9c5445514cae7ab7e48e9b, clean=true
```

C 臂被**人为退化**（只报 1 个 oracle 点 + 1 条已知错误主张），报告如实显示
`recall 0.25 / fp 1`，并给出退化说明——不隐藏 V3 的退化。

## 3. 复算（第三方可独立核对）

报告里的 `recompute` 字段给出确切命令，例如：

```sh
python3 scripts/arena.py history --cohort track \
  --root <TMP>/v7-comparison/scoring \
  --oracle-points P-1,P-2
```

`scoring/` 中是评分者（harness）写下的真实 mappings + `EVALUATION_COMPLETED`；
`history` 输出按 `units[].trial` 分组即得每臂 TP/FP/FN（`A-r1` / `B-r1` / `C-r1`），
与报告逐臂一致（已由 `test_the_documented_recompute_command_reproduces_the_arm_numbers`
锁死）。

## 4. 什么是真实的、什么是合成的

| 部件 | 真实性 | 说明 |
|---|---|---|
| V1 基线 | **真实** | detached worktree，HEAD 必须等于 full SHA、工作树必须干净、`scripts/arena.py` 存在；否则 BLOCKED_EXTERNAL |
| V1 协议 | **真实** | V1 原生 `start → wait → freeze → reveal`；freeze 用 V1 自己的 `packet-hash.json`/`blind-map.json` |
| Worker | 合成（显式） | `tests/support/synthetic_agent.py` 写出 schema 合法的 `result.json`；`/bin/true` 不会被接受（spec 不允许注入 agent_command） |
| Judge | 合成（显式） | harness 用固定测试规则（finding 数）写 slot 化 verdict/scorecard；不读 blind map 直到 reveal |
| 质量评分 | 独立 | 归一化 claim 与冻结 oracle 按"空白归一化后相等"匹配，写成真实 mapping + 显式 completion，再由 `aggregation.evaluate` 出数 |
| 成本 | 未知 | 合成 run 不记录成本 → 报告 `unknown`，绝不写 0 |

真实模型臂不在本命令范围内：`spec_from_dict` 拒绝 `"synthetic": false`，
避免在没有授权的情况下自动跑模型。

## 5. 缺失环境

不给 `--v1-root`/`--v1-worktree`：B 臂记录为
`{"state": "BLOCKED_EXTERNAL", "reason": "no V1 root supplied ..."}`，
A/C 仍真实执行并评分，报告 `summary.blocked = 1`、退出码 3，`v1.reproduce`
给出完整手工复现命令。**不会**把 V3 当作 V1 基线。

## 6. 清理

```sh
git worktree remove --force <TMP>/v7-v1
rm -rf <TMP>/v7-comparison
```

测试用例在 `tearDown` 中自行移除 worktree 并 `git worktree prune`。
