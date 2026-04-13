"""
orchestrator.py - Entry point.

Usage:
    python orchestrator.py \
        --task-type code_refactor \
        --input "Refactor auth module to JWT with refresh" \
        --workers 3 \
        --max-qa-retries 2
"""
from __future__ import annotations
import argparse
import json
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import yaml

# Allow running as `python scripts/orchestrator.py` from project root
sys.path.insert(0, str(Path(__file__).resolve().parent))

from llm_router import LLMRouter
from token_tracker import TokenTracker
from manager import Manager
from submanager import SubManager
from worker import Worker


ROOT = Path(__file__).resolve().parent.parent
ROUTING_PATH = ROOT / "config" / "llm_routing.yaml"
AGENTS_PATH = ROOT / "config" / "agents.yaml"


def _run_batch(sub: SubManager, workers_pool: list[Worker],
               batch: dict, max_worker_retries: int) -> dict:
    """Execute one batch in parallel. Returns {task_id: (output, qa_result)}."""
    results = {}

    def do_one(assignment: dict):
        slot = assignment["worker_slot"] % len(workers_pool)
        w = workers_pool[slot]
        task = assignment["task"]
        feedback = ""
        last_output = ""
        for attempt in range(max_worker_retries + 1):
            last_output = w.execute(task, feedback)
            qa = sub.qa(task, last_output)
            if qa.get("overall") == "PASS":
                return task["task_id"], last_output, qa
            feedback = qa.get("correction_notes", "") or "Previous attempt failed QA. Retry carefully."
        # Exhausted retries: return last output + failing QA
        return task["task_id"], last_output, qa

    with ThreadPoolExecutor(max_workers=len(workers_pool)) as pool:
        futures = [pool.submit(do_one, a) for a in batch["assignments"]]
        for f in as_completed(futures):
            tid, out, qa = f.result()
            results[tid] = (out, qa)
    return results


def run(args):
    run_id = f"r_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
    with open(AGENTS_PATH) as f:
        agents_cfg = yaml.safe_load(f)
    log_dir = agents_cfg["orchestrator"]["log_dir"]

    router = LLMRouter(str(ROUTING_PATH), str(AGENTS_PATH))
    tracker = TokenTracker(str(AGENTS_PATH), run_id, log_dir)

    manager = Manager(router, tracker, args.task_type, args.manager_model)
    sub = SubManager(
        router, tracker,
        pool_size=args.workers,
        max_qa_retries=args.max_qa_retries,
    )
    workers_pool = [Worker(router, tracker, slot_id=i) for i in range(args.workers)]

    run_log = tracker.log_dir / "run.log"

    def log(msg: str):
        line = f"[{time.strftime('%H:%M:%S')}] {msg}"
        print(line)
        with run_log.open("a") as f:
            f.write(line + "\n")

    log(f"Run {run_id} starting (task_type={args.task_type})")

    # 1) Manager plans
    log("Manager: planning...")
    plan = manager.plan(args.input, args.context or "")
    (tracker.log_dir / "plan.json").write_text(json.dumps(plan, indent=2, ensure_ascii=False))
    log(f"Manager produced plan with {sum(len(p['tasks']) for p in plan.get('phases', []))} tasks")

    max_cycles = agents_cfg["orchestrator"]["max_manager_rejection_cycles"]
    worker_results, qa_results = {}, {}

    for cycle in range(1, max_cycles + 1):
        log(f"=== Cycle {cycle} ===")
        # 2) Sub-manager dispatches
        batches = sub.dispatch(plan)
        log(f"Sub-manager dispatched {len(batches)} batch(es)")

        cycle_worker_results, cycle_qa = {}, {}
        for b_idx, batch in enumerate(batches, 1):
            log(f"  Running batch {b_idx}/{len(batches)} with {len(batch['assignments'])} task(s)")
            batch_res = _run_batch(
                sub, workers_pool, batch,
                max_worker_retries=agents_cfg["workers"]["max_retries_per_worker"],
            )
            for tid, (out, qa) in batch_res.items():
                cycle_worker_results[tid] = out
                cycle_qa[tid] = qa

        worker_results.update(cycle_worker_results)
        qa_results.update(cycle_qa)

        # 3) Sub-manager consolidates
        submission = sub.consolidate(plan, worker_results, qa_results)
        (tracker.log_dir / f"submission_cycle{cycle}.json").write_text(
            json.dumps(submission, indent=2, ensure_ascii=False)
        )

        # 4) Manager final check
        log("Manager: final check...")
        decision = manager.final_check(plan, submission, {"tasks": qa_results})
        (tracker.log_dir / f"manager_decision_cycle{cycle}.json").write_text(
            json.dumps(decision, indent=2, ensure_ascii=False)
        )
        log(f"Manager decision: {decision.get('decision')}")

        if decision.get("decision") == "APPROVE":
            # Write final output
            final_path = tracker.log_dir / "final_output.md"
            final_path.write_text(_render_final(plan, submission))
            tracker.save()
            log(f"APPROVED. Output: {final_path}")
            log(f"Token report: {tracker.log_dir / 'token_report.json'}")
            return 0

        # REJECTED: trim worker_results for tasks the Manager wants redone
        hints = decision.get("redistribution_hints", [])
        if not hints:
            log("Manager rejected without hints; stopping.")
            break
        redo_ids = {h["task_id"] for h in hints}
        for tid in redo_ids:
            worker_results.pop(tid, None)
            qa_results.pop(tid, None)
        # Inject correction notes into the plan for those tasks
        for phase in plan.get("phases", []):
            for t in phase.get("tasks", []):
                for h in hints:
                    if t["task_id"] == h["task_id"]:
                        t.setdefault("acceptance_criteria", []).append(
                            f"CORRECTION: {h['correction']}"
                        )

    tracker.save()
    log(f"Run halted after {max_cycles} cycles without approval. Flagged needs_human.")
    (tracker.log_dir / "STATUS").write_text("needs_human\n")
    return 2


def _render_final(plan: dict, submission: dict) -> str:
    lines = [f"# {plan.get('goal', 'Final Deliverable')}\n"]
    for t in submission.get("tasks", []):
        lines.append(f"## Task {t['task_id']}\n")
        lines.append(str(t.get("output", "")))
        lines.append("\n")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--task-type", required=True,
                    help="Key from config/llm_routing.yaml")
    ap.add_argument("--input", required=True, help="User request text")
    ap.add_argument("--context", default="", help="Optional extra context")
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--max-qa-retries", type=int, default=2)
    ap.add_argument("--manager-model", default=None,
                    help="Override routing, format 'provider/model'")
    args = ap.parse_args()
    sys.exit(run(args))


if __name__ == "__main__":
    main()
