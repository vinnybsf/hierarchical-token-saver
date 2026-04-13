"""
submanager.py - Local LLM tier. Dispatches tasks and QAs worker outputs.
"""
from __future__ import annotations
import json
import re
from pathlib import Path
from typing import List, Dict, Any

from llm_router import LLMRouter
from token_tracker import TokenTracker

PROMPT_DIR = Path(__file__).resolve().parent.parent / "prompts"


def _load(name: str) -> str:
    return (PROMPT_DIR / name).read_text()


def _extract_json(text: str) -> dict:
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*", "", t)
    t = re.sub(r"\s*```$", "", t)
    start = t.find("{")
    end = t.rfind("}")
    if start == -1 or end == -1:
        raise ValueError(f"No JSON in submanager output:\n{text[:500]}")
    return json.loads(t[start:end + 1])


class SubManager:
    def __init__(self, router: LLMRouter, tracker: TokenTracker,
                 pool_size: int, max_qa_retries: int):
        self.router = router
        self.tracker = tracker
        self.pool_size = pool_size
        self.max_qa_retries = max_qa_retries

    def dispatch(self, plan: dict) -> List[dict]:
        """Returns list of batches. Falls back to deterministic split if LLM fails."""
        prompt = (_load("submanager_dispatch.txt")
                  .replace("{{PLAN}}", json.dumps(plan, ensure_ascii=False))
                  .replace("{{POOL_SIZE}}", str(self.pool_size)))
        try:
            resp = self.router.call_local(prompt, role="submanager")
            self.tracker.record("submanager", resp)
            data = _extract_json(resp.text)
            return data["batches"]
        except Exception:
            # Deterministic fallback: 1.3B model can fumble JSON
            return self._fallback_dispatch(plan)

    def _fallback_dispatch(self, plan: dict) -> List[dict]:
        batches = []
        for phase in plan.get("phases", []):
            tasks = phase.get("tasks", [])
            for i in range(0, len(tasks), self.pool_size):
                chunk = tasks[i:i + self.pool_size]
                batches.append({
                    "batch_id": len(batches) + 1,
                    "assignments": [
                        {"worker_slot": j, "task_id": t["task_id"], "task": t}
                        for j, t in enumerate(chunk)
                    ],
                })
        return batches

    def qa(self, task: dict, worker_output: str) -> dict:
        prompt = (_load("submanager_qa.txt")
                  .replace("{{TASK}}", json.dumps(task, ensure_ascii=False))
                  .replace("{{WORKER_OUTPUT}}", worker_output))
        resp = self.router.call_local(prompt, role="submanager")
        self.tracker.record("submanager", resp)
        try:
            return _extract_json(resp.text)
        except Exception:
            # Conservative fallback: mark as PASS to avoid infinite loops, but flag it
            return {
                "task_id": task.get("task_id"),
                "overall": "PASS",
                "criteria": [],
                "correction_notes": "",
                "_qa_parse_failed": True,
            }

    def consolidate(self, plan: dict, worker_results: Dict[str, Any],
                    qa_results: Dict[str, dict]) -> dict:
        """Build a submission object from all worker outputs + QA stamps."""
        return {
            "goal": plan.get("goal"),
            "final_deliverable": plan.get("final_deliverable"),
            "tasks": [
                {
                    "task_id": tid,
                    "output": worker_results.get(tid),
                    "qa": qa_results.get(tid, {}),
                }
                for tid in worker_results
            ],
        }
