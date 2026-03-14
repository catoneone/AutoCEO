# Autonomous Agent-Loop Orchestration System

A self-organizing AI platform where a **Founder Agent** designs and iterates on a team of specialized AI roles to achieve any goal you give it.

## How It Works

```
Human → GOAL → [Founder designs org] → [Pipeline runs] → [Founder evaluates]
                                                                   ↓
                                                         modify / continue / done
```

1. You provide a goal string
2. The **Founder Agent** (powered by Claude) designs an organization of AI roles
3. Each role executes sequentially, passing outputs to downstream roles
4. The Founder evaluates results and either refines the pipeline or declares success
5. Repeat until the goal is achieved

## Quick Start

### 1. Install Dependencies

```bash
pip install -r requirements.txt
```

### 2. Set Your API Key

```bash
export ANTHROPIC_API_KEY=sk-ant-your-key-here
```

### 3. Run

```bash
python main.py --goal "Analyze the competitive landscape of LLM providers"
```

## CLI Arguments

| Argument | Default | Description |
|---|---|---|
| `--goal` | *(required)* | The objective to achieve |
| `--max-rounds` | `10` | Maximum pipeline iterations |
| `--model` | `claude-opus-4-5` | Claude model for all agents |
| `--fail-fast` | `False` | Stop pipeline on first role failure |
| `--no-color` | `False` | Plain text output (no Rich formatting) |
| `--output-file` | `None` | Write final output to a file |
| `--resume` | `False` | Resume from last saved round |
| `--log-level` | `WARNING` | Logging verbosity: DEBUG/INFO/WARNING/ERROR |

## Examples

```bash
# Research and analysis
python main.py --goal "Analyze the competitive landscape of LLM providers" --max-rounds 3

# Content creation
python main.py --goal "Write a technical blog post about Retrieval-Augmented Generation" \
               --output-file blog_post.md

# Business planning
python main.py --goal "Create a go-to-market strategy for a B2B SaaS developer tools company" \
               --max-rounds 5

# With debug logging
python main.py --goal "Summarize the history of machine learning" --log-level INFO
```

## Environment Variables

| Variable | Default | Description |
|---|---|---|
| `ANTHROPIC_API_KEY` | *(required)* | Your Anthropic API key |
| `CLAUDE_MODEL` | `claude-opus-4-5` | Model for role agents |
| `FOUNDER_MODEL` | `claude-opus-4-5` | Model for Founder Agent |
| `MAX_TOKENS_PER_ROLE` | `4096` | Token limit per role call |
| `MAX_TOKENS_FOUNDER` | `8192` | Token limit for Founder calls |
| `ROUNDS_DIR` | `rounds/` | Directory for saving round results |
| `LOG_LEVEL` | `INFO` | Default logging level |
| `ROLE_RETRY_LIMIT` | `2` | Max retries for role execution |
| `FOUNDER_RETRY_LIMIT` | `2` | Max retries for Founder calls |

## File Structure

```
workspace/
├── main.py                 # CLI entry point
├── config.py               # Environment config
├── models.py               # Pydantic data models
├── llm_client.py           # Anthropic API wrapper with retries
├── founder_agent.py        # Founder Agent implementation
├── role_executor.py        # Individual role execution
├── pipeline_runner.py      # One-round pipeline execution
├── loop_controller.py      # Main orchestration loop
├── orchestration_system.py # High-level facade (OrchestrationSystem)
├── display.py              # Display class (alias for ConsoleUI)
├── console_ui.py           # Rich terminal output
├── storage.py              # File-system persistence
├── utils.py                # Shared utilities
├── prompts/
│   ├── founder_system.txt  # Founder Agent system prompt
│   └── role_wrapper.txt    # Role output requirement template
├── rounds/                 # Auto-created; JSON files per round
└── requirements.txt        # Python dependencies
```

## Programmatic Usage

```python
from orchestration_system import OrchestrationSystem

system = OrchestrationSystem(
    goal="Analyze the top 5 Python web frameworks",
    max_rounds=5,
    model="claude-opus-4-5",
)
result = system.run()
print(result)
```

Or async:

```python
import asyncio
from orchestration_system import OrchestrationSystem

async def main():
    system = OrchestrationSystem(goal="...", max_rounds=5)
    result = await system.run_async()
    print(result)

asyncio.run(main())
```

## Architecture

The system has four layers:

1. **Meta-Layer** (`founder_agent.py`) — The Founder Agent designs and refines the pipeline each round
2. **Orchestration Layer** (`loop_controller.py`) — Runs the Founder → Pipeline → Evaluate loop
3. **Execution Layer** (`pipeline_runner.py` + `role_executor.py`) — Runs individual roles sequentially
4. **Infrastructure Layer** — `llm_client.py`, `storage.py`, `console_ui.py`, `models.py`, `config.py`

## Data Persistence

Every round is saved as a JSON file in the `rounds/` directory:
- `rounds/round_001.json` — Full RoundResult including all role outputs
- `rounds/pipeline_current.json` — Current pipeline definition

These files allow you to inspect intermediate results and resume interrupted runs.

## Error Handling

- **LLM rate limits**: Exponential backoff with up to 3 retries
- **Invalid JSON from LLM**: Regex extraction + retry with schema reminder
- **Role output schema mismatch**: One retry with validation error context
- **Founder parse failure**: Fallback to previous pipeline or minimal default
- **Max rounds exceeded**: Graceful exit with partial results saved
- **Missing API key**: Clear error message and immediate exit
- **Keyboard interrupt**: Graceful shutdown with saved state
