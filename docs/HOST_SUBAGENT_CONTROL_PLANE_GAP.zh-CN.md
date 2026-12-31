# 架构短板说明与演进方案：宿主无关的多 Subagent 控制面协议

> **状态**：问题记录与下一阶段设计草案（基于实测实验沉淀，待进入实现阶段）  
> **适用分支**：`feat/rsi-worktree-evolution`

---

## 1. 核心定位重申

`AgentTeamGraph`（ATG）**本身不绑定任何特定的 Coding Agent**（无论宿主是 Antigravity、Claude Code、Codex 还是 Cursor）。

真正决定 ATG 价值的核心问题只有一个：

> **当用户在任意宿主 Coding Agent 中启动多个 Subagent 协作时，ATG 作为底层控制面，能否让这个多 Subagent 团队跑得更快、更稳、零冲突、可度量，并支持可验证的递归自我改进（RSI）？**

---

## 2. 实证发现（脱敏汇总）

基于两类可控对照实验，我们验证了多 Agent 协作与 RSI 的两条关键规律：

### 2.1 团队拓扑效率规律（3 模块代码审计，11 项客观事实基准）

| 协作拓扑 | 相对速度（墙钟时间） | 事实准确率 | 核心现象 |
| :--- | :---: | :---: | :--- |
| 单 Agent | `1.00×` | `10 / 11` | 串行读取上下文，耗时线性增长 |
| 3 专职 Subagent 扁平并行 | **`1.45×`** | **`11 / 11`** | 职责正交切分，并行显著提速且信息完整 |
| 3 并行 + 1 纯 LLM Verifier 层 | `0.56×` | `8 / 11` | 缺少一手源码上下文的评审层拖慢速度，并将正确结论误改为过期文档内容 |

**结论**：多 Subagent 提效的关键是**扁平并行 + 确定性硬裁判**，应避免叠放信息不对称的纯 LLM 审核层。

### 2.2 同模型多路 vs 异构模型 RSI 对照（通用 Python 内存检索热路径优化）

在统一的外置不可篡改裁判下（40 项单元测试门禁 + 90 条完全不重复一次性查询防缓存作弊 + 严格输出一致性哈希 + 冷启动耗时上限 + 不可修改路径锁死）：

- **单模型 CLI 3 路并行竞优（走 ATG 隔离 Worktree）**：3 个候选全部通过单测与零退化门禁并产出干净 `.patch`，最佳候选实现 **`1.23×` 提速**（平均查询延迟 `-18.6%`），证明 ATG 的隔离 Worktree、防作弊裁判与实验账本链路已完整跑通。
- **异构宿主 Coding Agent 独立求解（同一基线与同一外置裁判）**：识别出语料级常量预计算、路由前缀索引化与文档级懒解析等深层结构瓶颈，在同一零退化与防缓存门禁下实现 **`2.83×` 提速**（平均延迟 `-64.6%`，P95 降低约 `67%`）。

**结论**：同模型重复多路容易收敛到相近的局部补丁；**支持宿主原生多 Subagent 与异构模型自由接入同一套 ATG 隔离区与硬裁判**，才能真正打开 RSI 的收益上限。

---

## 3. 当前实现的三大架构短板

### 短板 1（最关键）：黑盒推式执行（Push-Only）阻断宿主原生多 Subagent 接入

- **现状**：当前 `EvolutionEngine.run_generation()` 以及 MCP 工具 `atg_run_evolution_experiment` 采用**单体黑盒闭环**——在单次调用内部包办「创建 Worktree → 内部拉起外部 CLI 子进程 → 评测 → 删除 Worktree」。
- **痛点**：
  1. 当用户使用宿主 Coding Agent 自身的原生多 Subagent 能力（例如宿主内置的 `invoke_subagent` / workflow / swarm / Task 子代理）时，**无法直接认领 ATG 分配的隔离 Worktree**，也无法在完工后直接提交给 ATG 外置裁判并进入 `Evolution Ledger` 记账；
  2. 在前述对照中，异构宿主产出的最优解（`2.83×` 提速）被迫绕开 ATG 手工建 Worktree、手工跑裁判、手工导出补丁，导致最核心的对照数据与进化经验无法自动沉淀进 ATG 账本；
  3. 难以在一次 Tournament 中低成本组合“宿主原生 Subagent + 外部 CLI Agent”的混合异构竞优。

### 短板 2：Split 并行分工模式缺少多补丁集成试合门禁（Integration Merge Gate）

- **现状**：Split 模式下多个 Subagent 通过 `owned_paths` 避免文件级冲突，并各自在独立 Worktree 内跑完单测；但 ATG 尚未在收尾阶段自动将全部通过候选的 `.patch` 试合到一个临时集成 Worktree 中重跑全量裁判。
- **风险**：即使文件修改路径零重叠，跨模块的接口签名、配置假设或共享状态仍可能产生**隐性语义冲突**。没有集成试合门禁，就无法证明多 Subagent 协同产出的最终合并态真正可交付。

### 短板 3：执行期缺少细粒度实时状态回传

- **现状**：实验记录在整代运行完全结束后才一次性写入持久化账本，看板在长任务运行期间看不到各个 Subagent 的实时阶段变化。
- **影响**：多 Subagent 并发执行耗时通常在数分钟级别，缺少 `ALLOCATED → CODING → EVALUATING → KEPT / DISCARDED` 的流式状态不利于人工监控、早停止损与效率归因。

> **附注（本次提交同步修复的平台工程问题）**：在 Windows 环境下，非交互式 `codex exec` 启用 `--ignore-user-config` 隔离坏配置时，会同时跳过用户配置里的 `windows.sandbox` 项，导致 `--sandbox workspace-write` 被静默降级为 `read-only`。本次已在 `src/agentteamgraph/adapters/cli_agent.py` 中对 Windows 可写工作区显式注入官方参数 `-c windows.sandbox="unelevated"` 并补充单元测试，确保隔离 Worktree 可正常写入且仍严格受限于工作区沙盒。

---

## 4. 下一阶段改造方案：宿主无关的多 Subagent 控制面协议

保留现有 `atg_run_evolution_experiment`（继续兼容无人值守 CLI 批跑），在其底层复用现有 `GitWorktreeManager`、`DeterministicEvaluator` 与 `AppStore`，拆出 **3 个状态化控制面原语**（MCP 工具 + REST API 同步暴露）：

```text
Host Coding Agent (Antigravity / Claude Code / Codex / Cursor ...)
  │
  ├─ 1. atg_begin_experiment(...)
  │     └─ 测干净基线 + 读取跨代记忆 + 分配 N 个隔离 Worktree + 落库 RUNNING
  │
  ├─ 2. 宿主自由并发派发 N 个原生/异构 Subagent
  │     ├─ Subagent 1 ──► 编辑 worktree_1（受 owned_paths / immutable_paths 约束）
  │     ├─ Subagent 2 ──► 编辑 worktree_2
  │     └─ Subagent 3 ──► 编辑 worktree_3
  │
  ├─ 3. atg_evaluate_candidate(experiment_id, candidate_id, ...)  [逐个完工即评]
  │     └─ git diff 审计 + 防篡改/越界检查 + 外置确定性裁判 + 导出 .patch + 刷新看板
  │
  └─ 4. atg_finalize_experiment(experiment_id)
        ├─ Tournament：按硬指标择优定冠，写入跨代 lesson
        ├─ Split：创建临时集成 Worktree，依次 git apply 全部合格 .patch 并重跑集成裁判
        └─ 强制回收全部临时 Worktree，主仓保持零污染
```

### 接口职责设计

1. **`atg_begin_experiment`**
   - 输入：`repo_path`、`title`、`objective`、`mode`（`split` / `tournament` / `single`）、`evaluator`、`candidates`（含 `label`、`hypothesis`、`owned_paths`、`executor_tag`）。
   - 动作：
     - 解析仓库 `HEAD`，在临时基线 Worktree 中执行确定性裁判获取 `metric_before`；
     - 从 `AppStore` 提取历史代际 `KEEP / DISCARD` 教训形成 `prior_archive_summary`；
     - 为每个候选创建独立隔离 Worktree，并在数据库落地 `RUNNING` 态实验与各候选 `ALLOCATED` 态记录；
     - 返回 `experiment_id`、基线得分、每个候选的绝对/相对 Worktree 路径与可直接派发的上下文简报。
2. **`atg_evaluate_candidate`**
   - 输入：`experiment_id`、`candidate_id`、`summary`、`executor_tag`（如 `host_subagent` / `codex_cli` / `claude_subagent`）、可选 `tokens_total` / `elapsed_s`。
   - 动作：
     - 检查该候选 Worktree 的 `git diff`；
     - Fail-closed 校验 `immutable_paths`（反作弊）与 Split 模式 `owned_paths`（防越界）；
     - 在隔离 Worktree 内执行 `DeterministicEvaluator` 并与 `metric_before` 计算 `delta`；
     - 导出独立 `.patch` 产物，实时更新该候选状态为 `EVALUATED` / `KEEP_CANDIDATE` / `DISCARD` 并同步到 Web 看板。
3. **`atg_finalize_experiment`**
   - 输入：`experiment_id`、`require_hitl_review`（默认 `true`）。
   - 动作：
     - **Tournament**：在全部通过门禁且满足 `min_delta` 的候选中选出最优者进入 `PENDING_REVIEW`（或 `KEEP`），其余记为 `DISCARD` 并保留对比数据；
     - **Split**：新建临时 `_integration` Worktree，按序 `git apply` 所有合格候选的 `.patch`；若合并冲突或集成裁判失败则明确标记集成失败并定位冲突候选，通过则产出统一集成 `.patch`；
     - 计算整代 `wall_seconds`、`agent_count`、`total_tokens`、生成结构化跨代 `lesson`，并在 `finally` 中回收全部临时 Worktree 与临时分支。

---

## 5. 下一阶段验收标准

完成上述协议改造后，使用宿主 Coding Agent 原生多 Subagent 实跑两组对照实验验证 ATG 表现：

1. **Split 并行效率验证**：同一多模块工程任务，对比「1 个宿主 Agent 单干」vs「宿主指挥 3 个原生 Subagent + ATG Split（隔离 Worktree + 集成试合门禁）」的墙钟时间、集成一次通过率与 Token 消耗。
2. **Tournament 异构 RSI 验证**：同一外置防作弊裁判下，由宿主通过 `begin → 原生/异构 Subagent 并发求解 → evaluate → finalize` 跑完多代迭代，验证跨代记忆复用效果与指标持续净提升。
