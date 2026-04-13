"""
worker.py - Local LLM tier. Executes a single task.
"""
from __future__ import annotations
from pathlib import Path

from llm_router import LLMRouter
from token_tracker import TokenTracker

PROMPT_DIR = Path(__file__).resolve().parent.parent / "prompts"


def _load(name: str) -> str:
    return (PROMPT_DIR / name).read_text()


class Worker:
    def __init__(self, router: LLMRouter, tracker: TokenTracker, slot_id: int):
        self.router = router
        self.tracker = tracker
        self.slot_id = slot_id

    def execute(self, task: dict, feedback: str = "") -> str:
        import json as _j
        prompt = (_load("worker_execute.txt")
                  .replace("{{TASK}}", _j.dumps(task, ensure_ascii=False))
                  .replace("{{FEEDBACK}}", feedback or "(first attempt)"))
        resp = self.router.call_local(prompt, role="workers")
        self.tracker.record("worker", resp)
        return resp.text.strip()
