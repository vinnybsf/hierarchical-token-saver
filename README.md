# Hierarchical Token Saver

Three-tier agent orchestration that keeps paid-LLM tokens to a minimum:

- **Manager** — paid LLM (per routing table). Plans and does final approval.
- **Sub-manager** — DeepSeek Coder 1.3B on your VPS. Dispatches work and runs QA.
- **Workers** — DeepSeek Coder 1.3B on your VPS (parallel pool). Do the actual work.

## Install

```bash
cd hierarchical-token-saver
python -m venv .venv && source .venv/bin/activate
pip install httpx pyyaml
```

## Configure

1. Edit `config/agents.yaml`:
   - Set `local_llm.base_url` to your VPS endpoint (OpenAI-compatible — vLLM, Ollama, LM Studio, TGI, etc.).
   - Adjust `workers.pool_size`, retry counts, timeouts.

2. Edit `config/llm_routing.yaml`:
   - Map each `task_type` you plan to use → which paid provider/model.

3. Set env vars for paid providers:
   ```bash
   export ANTHROPIC_API_KEY=...
   export OPENAI_API_KEY=...
   ```

## Run

```bash
python scripts/orchestrator.py \
  --task-type cnc_process_doc \
  --input "Draft a process doc for aluminum profile CNC cell with cycle-time breakdown" \
  --workers 3 \
  --max-qa-retries 2
```

Override the Manager model for a single run:
```bash
python scripts/orchestrator.py ... --manager-model anthropic/claude-opus-4-6
```

## Output

Each run writes to `logs/<run_id>/`:
- `plan.json` — Manager's plan
- `submission_cycleN.json` — Sub-manager's consolidated output per cycle
- `manager_decision_cycleN.json` — APPROVE/REJECT + feedback
- `final_output.md` — final deliverable (on APPROVE)
- `token_report.json` — token spend per tier + estimated savings vs. all-paid baseline
- `token_records.json` — raw per-call records
- `run.log` — human-readable log
- `STATUS` — `needs_human` if the run halted without approval

## Rejection flow

1. Workers execute → Sub-manager QAs each output (up to N retries per worker).
2. Sub-manager consolidates → Manager reviews.
3. If Manager rejects, its `redistribution_hints` inject correction criteria into the flagged tasks and the Sub-manager redispatches only those tasks. Up to 3 Manager rejection cycles.

## Cost control

- Manager is the only paid caller. Typical spend per run: **~2 calls** (plan + final check), plus one call per rejection cycle.
- Sub-manager and Workers run on your VPS — zero marginal cost.
- `token_report.json` gives you a concrete savings number vs. an all-paid baseline.

## Extending

- **New task type:** add a row to `llm_routing.yaml` and (optionally) a specialized prompt in `prompts/`.
- **Different local model:** change `local_llm.model` in `agents.yaml`. DeepSeek Coder 1.3B is fast but limited — for tasks heavier on reasoning, point at a larger local model (Qwen2.5-Coder-7B, Llama-3.1-8B, etc.) without touching code.
- **Alternative Worker pool:** spin up a separate endpoint for Workers if you want different hardware or quantization.

## Known limits of DeepSeek Coder 1.3B at the Sub-manager tier

The Sub-manager's dispatch step asks for strict JSON. A 1.3B model can fumble structured output under load. The code includes a deterministic fallback dispatcher (`SubManager._fallback_dispatch`) that splits the plan by phase and pool size if the LLM's JSON is unparseable. The QA step also has a conservative fallback. If you see repeated QA parse failures in `token_records.json`, consider bumping the Sub-manager to a slightly larger model (3B–7B) while keeping Workers at 1.3B.
