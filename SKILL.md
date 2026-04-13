---
name: hierarchical-token-saver
version: 1.0.0
description: Hierarchical multi-agent orchestration skill that minimizes paid-LLM token spend by delegating execution and QA to a local open-source LLM (DeepSeek Coder 1.3B on VPS), reserving the paid LLM for planning and final approval only. Use when the user wants to run complex multi-step tasks (code generation, refactoring, research, document drafting, data pipelines) under strict token/cost budget. Trigger on phrases like "run this with token saving", "orchestrate with local LLM", "cheap run", "hierarchical agents", "use my VPS model for the heavy lifting".
license: MIT-0
---

# Hierarchical Token Saver

## Purpose

Reduce paid-LLM token consumption by 70–90% on multi-step tasks by splitting work across a three-tier agent hierarchy:

| Tier | Role | Model | When it runs |
|------|------|-------|--------------|
| Manager | Planning + final approval | Paid LLM (per routing table) | Start and end of each run |
| Sub-manager | Task distribution, QA, redistribution | DeepSeek Coder 1.3B (VPS) | Between every Manager turn and every Worker cycle |
| Workers (N) | Actual execution | DeepSeek Coder 1.3B (VPS) | Bulk of the work |

The paid LLM never sees raw worker output, only the sub-manager's consolidated, QA-approved summary plus any rejection feedback loops.

## When to use this skill

- Multi-step tasks where most steps are mechanical (code scaffolding, file edits, data extraction, boilerplate drafting).
- Tasks where the user explicitly asks for cost-controlled or token-efficient runs.
- Tasks where a local VPS model is available and the user wants to offload bulk work.

Do NOT use this skill for:
- Single-shot questions (adds overhead with no savings).
- Tasks requiring capabilities beyond DeepSeek Coder 1.3B (complex reasoning, long-context synthesis) unless the routing table escalates to the paid Manager.

## Architecture

```
User request
    │
    ▼
Manager (paid LLM, picked by routing table)
    │   produces: plan.json (compact: goals, tasks[], acceptance_criteria)
    ▼
Sub-manager (DeepSeek 1.3B on VPS)
    │   splits plan.json into worker assignments
    │   dispatches to worker pool
    ▼
Workers × N (DeepSeek 1.3B on VPS, parallel)
    │   each produces: artifact + self_report
    ▼
Sub-manager QA loop
    │   validates each artifact against acceptance_criteria
    │   if fail → re-dispatch with correction notes (max N retries)
    │   if pass → consolidate into submission.json
    ▼
Manager final check (paid LLM)
    │   approves OR rejects with feedback
    ▼
If rejected → back to Sub-manager (redistribution)
If approved → deliver to user + emit token_report.json
```

## Files in this skill

```
hierarchical-token-saver/
├── SKILL.md                      # this file
├── README.md                     # quickstart
├── config/
│   ├── llm_routing.yaml          # task_type → paid LLM mapping
│   └── agents.yaml               # VPS endpoint, retry limits, timeouts
├── prompts/
│   ├── manager_plan.txt          # paid LLM: produce compact plan
│   ├── manager_final_check.txt   # paid LLM: approve/reject
│   ├── submanager_dispatch.txt   # local: split plan → assignments
│   ├── submanager_qa.txt         # local: QA worker output
│   └── worker_execute.txt        # local: execute single assignment
├── scripts/
│   ├── orchestrator.py           # main entry point
│   ├── llm_router.py             # paid vs local routing
│   ├── manager.py                # Manager tier
│   ├── submanager.py             # Sub-manager tier
│   ├── worker.py                 # Worker tier
│   └── token_tracker.py          # cost + savings reporting
├── examples/
│   └── example_run.py            # end-to-end demo
└── logs/
    └── (run artifacts land here)
```

## Usage

```bash
# 1. Configure
cp config/agents.yaml.example config/agents.yaml
# edit: VPS URL, API keys, routing table

# 2. Run
python scripts/orchestrator.py \
    --task-type code_refactor \
    --input "Refactor the auth module to use JWT with refresh tokens" \
    --workers 3 \
    --max-qa-retries 2

# 3. Review
cat logs/<run_id>/token_report.json
cat logs/<run_id>/final_output.md
```

## How the Manager picks its paid LLM

`config/llm_routing.yaml` maps `task_type` → `{provider, model}`. Example:

```yaml
code_refactor:     { provider: anthropic, model: claude-opus-4-6 }
code_scaffold:     { provider: anthropic, model: claude-sonnet-4-6 }
research_synth:    { provider: openai,    model: gpt-4o }
doc_drafting:      { provider: anthropic, model: claude-sonnet-4-6 }
data_analysis:     { provider: openai,    model: gpt-4o }
default:           { provider: anthropic, model: claude-sonnet-4-6 }
```

The Manager agent is instantiated fresh per run using this mapping. Override with `--manager-model provider/model`.

## Token accounting

Every LLM call (paid and local) is logged with prompt/completion token counts. `token_tracker.py` emits at end of run:

```json
{
  "run_id": "r_20260412_...",
  "paid_tokens":  { "prompt": 1824,  "completion": 612  },
  "local_tokens": { "prompt": 48310, "completion": 19822 },
  "paid_cost_usd": 0.042,
  "estimated_savings_vs_paid_only_usd": 1.47,
  "savings_pct": 97.2
}
```

## Failure handling

- Worker timeout → Sub-manager reassigns to another worker slot.
- QA rejection → up to `max_qa_retries` retries with correction notes.
- Manager final rejection → Sub-manager receives structured feedback and redistributes (counts as a full retry cycle).
- Hard cap: 3 Manager rejection cycles. After that, run is flagged `needs_human` and halts.

## Extension points

- Swap DeepSeek Coder 1.3B for any OpenAI-compatible endpoint (vLLM, Ollama, LM Studio, TGI) — edit `config/agents.yaml`.
- Add task types by appending to `llm_routing.yaml` and optionally providing a custom prompt in `prompts/`.
- Add telemetry by hooking `token_tracker.emit()`.
