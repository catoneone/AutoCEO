# 自主 Agent-Loop 编排系统 — 架构设计

> **版本：** 1.0.0
> **日期：** 2026-03-14
> **作者：** Architect Agent (Claude)

---

## 1. 系统概览

本系统实现了一个**自主 agent-loop 编排平台**，用户只需提供一个*目标字符串*，系统即可自组织一个 AI 角色团队，通过迭代协作来达成目标。

### 核心理念

```
用户 → 目标 → [Founder Agent 设计组织架构] → [Pipeline 循环]
                                                    ↓
                                         角色1 → 角色2 → … → 角色N
                                                    ↓
                                         Founder 评估结果
                                                    ↓
                                       修改 / 继续 / 完成
```

**Founder Agent** 是元编排器：它没有固定的领域知识，但具备推理*什么样的团队结构和流程*最适合达成既定目标的能力。每一轮，它观察累积结果并自适应地重塑 pipeline。

---

## 2. 完整文件结构

```
workspace/
├── main.py                    # CLI 入口；编排主循环
├── config.py                  # 环境配置、模型常量、默认值
├── models.py                  # 所有 Pydantic 数据模型（Role、Pipeline 等）
├── founder_agent.py           # Founder Agent：设计与修改 pipeline
├── role_executor.py           # 通过 LLM 执行单个角色
├── pipeline_runner.py         # 按顺序运行一轮完整的 pipeline
├── loop_controller.py         # 管理外层 agent loop 生命周期
├── storage.py                 # 将每轮结果持久化到 workspace/rounds/
├── console_ui.py              # 基于 Rich 的美观终端输出
├── llm_client.py              # Anthropic Claude API 轻量封装
├── utils.py                   # 共享工具函数（JSON 解析、重试等）
├── prompts/
│   ├── founder_system.txt     # Founder Agent 的系统提示词
│   └── role_wrapper.txt       # 包装每个角色系统提示词的模板
├── rounds/                    # 自动创建；每轮结果的 JSON 文件
│   ├── round_001.json
│   ├── round_002.json
│   └── …
├── design_spec.json           # 本架构的机器可读规格
├── ARCHITECTURE.md            # 本文档
└── requirements.txt           # Python 依赖
```

---

## 3. 核心类与职责

### 3.1 `models.py` — 数据模型（Pydantic）

```python
class Role(BaseModel):
    id: str                        # 唯一标识符，如 "researcher"
    name: str                      # 人类可读名称
    description: str               # 角色职责描述
    system_prompt: str             # 该角色的完整 LLM 系统提示词
    input_schema: dict             # 描述期望输入字段的 JSON Schema
    output_schema: dict            # 描述输出字段的 JSON Schema
    depends_on: list[str]          # 上游角色 ID 列表（其输出作为本角色输入）
    temperature: float = 0.7

class Pipeline(BaseModel):
    version: int                   # 每次 Founder 修改时递增
    roles: list[Role]              # 有序角色列表
    execution_order: list[str]     # 按顺序排列的角色 ID
    created_at: datetime
    modified_at: datetime

class RoleResult(BaseModel):
    role_id: str
    role_name: str
    input_data: dict               # 传入该角色的数据
    output_data: dict              # LLM 解析后的 JSON 输出
    raw_response: str              # 完整 LLM 文本（用于调试）
    tokens_used: int
    duration_seconds: float
    success: bool
    error: str | None

class RoundResult(BaseModel):
    round_number: int
    pipeline_version: int
    goal: str
    role_results: list[RoleResult]
    founder_reasoning: str
    founder_action: Literal["define", "modify", "done"]
    final_output: str | None       # 当 action == "done" 时填充
    started_at: datetime
    completed_at: datetime
    total_tokens: int

class FounderOutput(BaseModel):
    action: Literal["define", "modify", "done"]
    pipeline: Pipeline | None      # define/modify 时必填
    reasoning: str                 # Founder 的推理链
    final_output: str | None       # 最终答案/交付物（仅 action=done 时）
    modifications_summary: str | None  # 修改说明（仅 action=modify 时）

class LoopState(BaseModel):
    goal: str
    current_round: int
    max_rounds: int
    pipeline: Pipeline | None
    round_results: list[RoundResult]
    status: Literal["initializing", "running", "done", "max_rounds_reached", "error"]
    final_output: str | None
```

### 3.2 `llm_client.py` — Anthropic API 封装

```python
class LLMClient:
    """
    Anthropic Python SDK 的轻量异步封装。
    负责：模型选择、重试逻辑、token 计数、错误标准化。
    """
    async def chat(
        self,
        system: str,
        messages: list[dict],
        temperature: float,
        max_tokens: int,
        response_format: Literal["text", "json"] = "json",
    ) -> LLMResponse
```

- 使用 `anthropic.AsyncAnthropic`
- 实现指数退避重试（速率限制/过载错误，最多重试 3 次）
- 通过后处理在 `response_format="json"` 时强制提取 JSON
- 将 token 使用量记录到遥测日志

### 3.3 `founder_agent.py` — Founder Agent

```python
class FounderAgent:
    """
    元编排器。给定目标和累积历史，
    设计或优化 pipeline，并决定何时完成。
    """
    async def decide(
        self,
        goal: str,
        round_results: list[RoundResult],
        current_pipeline: Pipeline | None,
    ) -> FounderOutput
```

内部流程：
1. 渲染 **Founder 系统提示词**（来自 `prompts/founder_system.txt`）
2. 构建用户消息，包含：目标、当前 pipeline JSON、所有轮次结果摘要
3. 调用 `LLMClient.chat(response_format="json")`
4. 将响应解析并验证为 `FounderOutput`
5. JSON 解析失败时优雅降级（要求 LLM 重新输出）

### 3.4 `role_executor.py` — 角色执行器

```python
class RoleExecutor:
    """
    以 LLM 调用的方式执行单个角色。
    从上游角色输出构建输入，调用 LLM，
    按角色的 output_schema 解析 JSON 响应。
    """
    async def execute(
        self,
        role: Role,
        accumulated_outputs: dict[str, dict],  # role_id → output_data
        goal: str,
        round_number: int,
    ) -> RoleResult
```

输入构建策略：
- 根据 `role.depends_on` 指定，从 `accumulated_outputs` 中提取字段
- 注入 `__goal__` 和 `__round__` 作为始终可用的上下文字段
- 将合并后的字典作为用户消息 JSON 传递

### 3.5 `pipeline_runner.py` — Pipeline 执行器

```python
class PipelineRunner:
    """
    在一轮中按顺序执行 pipeline 中的所有角色。
    收集 RoleResult 对象并构建 RoundResult。
    """
    async def run_round(
        self,
        pipeline: Pipeline,
        goal: str,
        round_number: int,
    ) -> list[RoleResult]
```

- 按 `pipeline.execution_order` 迭代
- 将累积输出字典传递给每个 RoleExecutor
- 处理单角色错误：标记 `success=False`，继续执行（可配置：快速失败 vs. 继续）
- 每个角色完成后发送 Rich 终端更新

### 3.6 `loop_controller.py` — 循环控制器

```python
class LoopController:
    """
    管理外层 agent loop：轮次生命周期、终止条件、
    状态持久化，以及 Founder 与 Pipeline 之间的协调。
    """
    async def run(self, goal: str, max_rounds: int) -> LoopState
```

这是将所有组件串联在一起的**核心编排器**（完整算法见第 4 节）。

### 3.7 `storage.py` — 持久化

```python
class Storage:
    def save_round(self, result: RoundResult) -> Path
    def load_round(self, round_number: int) -> RoundResult
    def load_all_rounds(self) -> list[RoundResult]
    def save_pipeline(self, pipeline: Pipeline) -> Path
    def load_latest_pipeline(self) -> Pipeline | None
```

- 保存到 `workspace/rounds/round_NNN.json`
- 当前 pipeline 保存到 `workspace/rounds/pipeline_current.json`
- 所有文件均为格式化的 JSON（Pydantic `.model_dump_json(indent=2)`）

### 3.8 `console_ui.py` — Rich 终端界面

```python
class ConsoleUI:
    def show_banner(self, goal: str)
    def show_round_start(self, round_number: int, pipeline: Pipeline)
    def show_role_executing(self, role: Role)
    def show_role_result(self, result: RoleResult)
    def show_round_complete(self, result: RoundResult)
    def show_founder_decision(self, output: FounderOutput)
    def show_pipeline_diff(self, old: Pipeline, new: Pipeline)
    def show_final_output(self, output: str)
    def show_error(self, error: Exception)
```

使用：`rich.console`、`rich.panel`、`rich.table`、`rich.syntax`、`rich.progress`、`rich.tree`

---

## 4. Agent Loop 算法（逐步说明）

```
循环控制器 — run(goal, max_rounds)
│
├─ 初始化
│   ├─ 创建 LoopState(goal, max_rounds, status="initializing")
│   ├─ ConsoleUI.show_banner(goal)
│   └─ 设置 round = 1, pipeline = None
│
├─ 循环 (round = 1 到 max_rounds):
│   │
│   ├─ [FOUNDER 阶段]
│   │   ├─ FounderAgent.decide(goal, 历史轮次结果, 当前pipeline)
│   │   ├─ ConsoleUI.show_founder_decision(founder_output)
│   │   │
│   │   ├─ 如果 action == "done":
│   │   │   ├─ 设置 final_output = founder_output.final_output
│   │   │   ├─ ConsoleUI.show_final_output(final_output)
│   │   │   └─ 跳出循环 → 返回 LoopState(status="done")
│   │   │
│   │   ├─ 如果 action == "define" 或 "modify":
│   │   │   ├─ 更新 pipeline = founder_output.pipeline
│   │   │   ├─ 如果是 modify: ConsoleUI.show_pipeline_diff(旧, 新)
│   │   │   └─ Storage.save_pipeline(pipeline)
│   │   │
│   │   └─ [验证 pipeline 至少有 1 个角色；否则报错]
│   │
│   ├─ [PIPELINE 执行阶段]
│   │   ├─ ConsoleUI.show_round_start(round, pipeline)
│   │   ├─ role_results = PipelineRunner.run_round(pipeline, goal, round)
│   │   │   └─ 对 execution_order 中的每个角色：
│   │   │       ├─ ConsoleUI.show_role_executing(role)
│   │   │       ├─ result = RoleExecutor.execute(role, 累积输出, goal, round)
│   │   │       ├─ ConsoleUI.show_role_result(result)
│   │   │       └─ accumulated_outputs[role.id] = result.output_data
│   │   │
│   │   ├─ 构建 RoundResult(round, pipeline.version, role_results, ...)
│   │   ├─ Storage.save_round(round_result)
│   │   └─ ConsoleUI.show_round_complete(round_result)
│   │
│   └─ round += 1
│
├─ 如果 round > max_rounds（循环耗尽）:
│   └─ 返回 LoopState(status="max_rounds_reached")
│
└─ 返回最终 LoopState
```

---

## 5. 数据模型详细说明

### 角色 JSON Schema（示例）
```json
{
  "id": "researcher",
  "name": "研究分析师",
  "description": "收集并综合与主题相关的信息",
  "system_prompt": "你是一位资深研究分析师...",
  "input_schema": {
    "type": "object",
    "properties": {
      "__goal__": {"type": "string"},
      "__round__": {"type": "integer"}
    },
    "required": ["__goal__"]
  },
  "output_schema": {
    "type": "object",
    "properties": {
      "findings": {"type": "array", "items": {"type": "string"}},
      "key_insights": {"type": "string"},
      "confidence": {"type": "number"}
    },
    "required": ["findings", "key_insights"]
  },
  "depends_on": [],
  "temperature": 0.5
}
```

### FounderOutput JSON Schema
```json
{
  "action": "define | modify | done",
  "reasoning": "解释决策的推理链...",
  "pipeline": {
    "version": 1,
    "roles": [...],
    "execution_order": ["role_id_1", "role_id_2"]
  },
  "final_output": "最终答案/交付物（仅当 action=done 时）",
  "modifications_summary": "修改了什么以及为什么（仅当 action=modify 时）"
}
```

---

## 6. Founder Agent 提示词结构

Founder Agent 系统提示词（`prompts/founder_system.txt`）分为 5 个部分：

### 第一部分：身份与使命
> 你是 Founder Agent — 一个构建和运行 AI 智能体组织以达成人类目标的元编排器。你拥有完全自主权来设计、部署和迭代你的团队。

### 第二部分：核心职责
- 第 1 轮（无历史结果）：设计初始 pipeline
- 后续轮次：评估结果并决定继续、修改或宣布完成
- 始终输出符合 FounderOutput schema 的有效 JSON

### 第三部分：Pipeline 设计原则
- 每个角色应有单一、明确的职责
- 执行顺序必须构成有效的 DAG（无循环）
- 输出 schema 必须足够具体，以便下游角色消费
- 角色应增量地向目标推进

### 第四部分：决策标准
- **define**：首次调用，尚无 pipeline
- **modify**：结果不完整、方向偏差，或新信息需要重组
- **done**：最新一轮中所有角色的累积输出构成了对目标的完整、高质量回答
- **高质量标准**：不要过早宣布完成；确保深度和正确性

### 第五部分：输出格式（严格 JSON）
在提示词中嵌入 `FounderOutput` 的完整 JSON schema 及字段描述。

---

## 7. 角色执行详细说明

### 输入构建

角色执行时，其输入按如下方式组装：

```python
input_data = {
    "__goal__": goal,
    "__round__": round_number,
    # 对于 role.depends_on 中的每个 role_id：
    role_id: accumulated_outputs[role_id],
    # 示例："researcher": {"findings": [...], "key_insights": "..."}
}
```

如果 `depends_on` 为空，角色仅接收 `__goal__` 和 `__round__`。

### 角色执行的 LLM 调用

```
SYSTEM: {role.system_prompt}
        ---
        你必须以有效的 JSON 对象响应，匹配以下 schema：
        {role.output_schema 的 JSON}
        不要在 JSON 对象之外包含任何文本。

USER:   {input_data 的 JSON}
```

### 输出验证

1. 从原始 LLM 响应中提取 JSON（处理 markdown 代码块）
2. 尝试 `jsonschema.validate(output, role.output_schema)`
3. 验证失败时：注入错误上下文后重试一次
4. 第二次失败时：返回部分输出，标记 `success=False`

---

## 8. 错误处理策略

| 错误类型 | 发生位置 | 处理策略 |
|---|---|---|
| LLM API 速率限制 | `llm_client.py` | 指数退避，最多重试 3 次 |
| LLM 返回无效 JSON | `founder_agent.py`、`role_executor.py` | 通过正则提取 JSON，重试一次 |
| 角色输出 schema 不匹配 | `role_executor.py` | 注入 schema 违规信息后重试 |
| 角色执行失败 | `pipeline_runner.py` | 标记角色失败，继续或快速失败 |
| Founder 输出无效动作 | `loop_controller.py` | 重试 Founder 调用一次 |
| Pipeline 无角色 | `loop_controller.py` | 抛出 `PipelineValidationError` |
| 达到最大轮次 | `loop_controller.py` | 优雅退出并返回部分结果 |
| 缺少 API 密钥 | `config.py` 启动时 | 立即退出并显示清晰错误信息 |

所有异常均被捕获并记录；系统永远不会静默崩溃。

---

## 9. 配置

### 环境变量

```bash
ANTHROPIC_API_KEY=sk-ant-...         # 必需
CLAUDE_MODEL=claude-opus-4-5         # 可选，默认：claude-opus-4-5
FOUNDER_MODEL=claude-opus-4-5        # 可选，默认：与 CLAUDE_MODEL 相同
MAX_TOKENS_PER_ROLE=4096             # 可选，默认：4096
MAX_TOKENS_FOUNDER=8192              # 可选，默认：8192
ROUNDS_DIR=workspace/rounds          # 可选，默认：workspace/rounds
LOG_LEVEL=INFO                       # 可选，默认：INFO
```

### CLI 参数（`main.py`）

```
python main.py --goal "分析 LLM 厂商的竞争格局"
               --max-rounds 10           # 默认：10
               --fail-fast               # 首个角色失败时停止 pipeline
               --no-color                # 禁用 Rich 格式化
               --output-file result.md   # 将最终输出保存到文件
               --resume                  # 从上次保存的轮次继续
```

---

## 10. 异步架构

- `main.py` 使用 `asyncio.run()` 作为顶层入口
- 所有 LLM 调用均为 `async`；在单轮 pipeline 内，角色**按顺序执行**（以维持数据流）
- `LLMClient` 使用 `anthropic.AsyncAnthropic`
- Founder 调用是异步的，在任何轮次开始前等待完成
- 未来扩展：没有 `depends_on` 重叠的角色可以通过 `asyncio.gather` 并发执行

---

## 11. 日志与可观测性

- 使用 Python `logging` 模块的结构化输出
- 每轮 JSON 文件捕获完整执行轨迹
- Token 使用量在 `RoundResult.total_tokens` 中汇总
- `console_ui.py` 提供实时可视化反馈：
  - 每轮进度条
  - 按颜色编码的角色状态（绿色=成功，红色=失败，黄色=执行中）
  - 可折叠的角色输出面板
  - 每轮结束时的汇总表格

---

## 12. 扩展点

| 功能 | 添加位置 |
|---|---|
| 并行角色执行 | `pipeline_runner.py` — 对独立角色使用 `asyncio.gather` |
| 工具使用 / 函数调用 | `role_executor.py` — 在 LLM 调用中添加 `tools` 参数 |
| 人机协作检查点 | `loop_controller.py` — 在 Founder 决策前暂停 |
| 跨轮次向量记忆 | `storage.py` — 添加嵌入存储集成 |
| 多 LLM 提供商 | `llm_client.py` — 抽象提供商接口 |
| Web 界面 | 新建 `server.py` — FastAPI + WebSocket 实时流式传输 |
| 成本追踪 | `llm_client.py` — 按模型/token 类型建立价格表 |
