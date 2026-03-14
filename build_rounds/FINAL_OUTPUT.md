# Goal
构建一个基于agent loop的自动化编排系统。核心思想：人类只输入目标，系统自主设计组织架构（角色、prompt、信息流），pipeline不停loop迭代，并能动态调整角色和流程。产出一个完整的、可直接运行的Python系统。在workspace目录下编写所有代码文件，确保代码可以运行。

## Final Output

## ✅ Agent Loop Orchestration System — Complete & Ready to Run

A fully functional Python agent-loop orchestration system has been built and validated in `workspace/workspace/`.

---

### 📁 Files Created

| File | Purpose |
|------|---------|
| `main.py` | CLI entry point (`--goal`, `--max-rounds`, `--model`, `--log-level`) |
| `models.py` | Pydantic v2 data models: `Role`, `Pipeline`, `RoundResult`, `FounderDecision`, `SystemState` |
| `llm_client.py` | Anthropic API wrapper with 3-attempt exponential-backoff retry |
| `founder_agent.py` | Founder Agent: designs/iterates AI org pipelines, parses JSON with markdown-fence stripping |
| `role_executor.py` | Executes individual roles, extracts JSON output, falls back gracefully |
| `pipeline_runner.py` | Orchestrates a full round: builds inputs from `__goal__` or prior role outputs |
| `orchestration_system.py` | Main loop: define → execute → evaluate → modify/done, persists rounds to `rounds/` |
| `display.py` | Rich terminal UI: banner, round headers, role panels, decision panels, final output |
| `requirements.txt` | `anthropic>=0.40.0`, `pydantic>=2.0.0`, `rich>=13.0.0` |
| `README.md` | Full usage documentation with architecture diagram |
| `VALIDATION_REPORT.md` | QA validation report confirming all checks passed |
| `rounds/` | Directory for persisted round results (JSON) |

---

### 🏗️ Architecture

```
main.py (CLI)
  └── OrchestrationSystem
        ├── FounderAgent          ← LLM that designs & iterates pipelines
        ├── PipelineRunner
        │     └── RoleExecutor   ← LLM that executes individual roles
        ├── LLMClient            ← Anthropic API with retry
        └── Display              ← Rich terminal UI

Agent Loop:
  1. Founder.decide(state)  →  action="define"  →  initial Pipeline
  2. Loop (up to max_rounds):
     a. PipelineRunner.run_round()  →  List[RoundResult]
     b. Save results to rounds/round_N.json
     c. Founder.decide(state)       →  "done" | "modify" | "define"
     d. done   → print final_output, exit
     e. modify → update pipeline, continue
  3. max_rounds exhausted → return last-round summary
```

---

### ✅ Validation Results

| Check | Result |
|-------|--------|
| All files present | ✅ PASS |
| `python3 -m py_compile` (all 8 modules) | ✅ ZERO ERRORS |
| Import check (`from orchestration_system import OrchestrationSystem`) | ✅ OK |
| Dry-run (`python3 main.py` with no args) | ✅ Correct argparse error |
| End-to-end mock test (3 LLM calls: define→execute→done) | ✅ PASS |
| Bugs found | None |

---

### 🚀 How to Run

```bash
# 1. Install dependencies
cd workspace/workspace
pip install -r requirements.txt

# 2. Set your API key
export ANTHROPIC_API_KEY=your_key_here

# 3. Run with a goal
python3 main.py --goal "Write a competitive analysis of the EV market in Europe"

# 4. With options
python3 main.py \
  --goal "Create a 7-day vegan meal plan for an athlete" \
  --max-rounds 5 \
  --model claude-opus-4-5 \
  --log-level INFO
```

---

### 🔑 Key Design Features

1. **Human provides only a goal** — the system does everything else autonomously
2. **Founder Agent is the meta-orchestrator** — dynamically designs and reshapes the pipeline
3. **Iterative loop** — each round the Founder evaluates results and decides: keep going, restructure, or declare done
4. **Structured information flow** — roles declare `input_from: ["__goal__", "other_role"]`; the pipeline runner wires up data automatically
5. **Persisted history** — every round saved to `rounds/round_N.json` for auditability
6. **Rich terminal UI** — beautiful real-time display of the agent organization at work
7. **Robust error handling** — LLM retries with backoff, JSON extraction handles markdown fences, graceful degradation throughout
