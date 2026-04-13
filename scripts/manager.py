"""
manager.py - Paid LLM tier. Plans and approves.
"""
from __future__ import annotations
import json
import re
from pathlib import Path
from typing import Optional

from llm_router import LLMRouter
from token_tracker import TokenTracker

PROMPT_DIR = Path(__file__).resolve().parent.parent / "prompts"


def _load(name: str) -> str:
    return (PROMPT_DIR / name).read_text()


def _extract_json(text: str) -> dict:
    """Strip markdown fences and parse. Fail loudly if invalid."""
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*", "", t)
    t = re.sub(r"\s*```$", "", t)
    # Find first { ... last }
    start = t.find("{")
    end = t.rfind("}")
    if start == -1 or end == -1:
        raise ValueError(f"No JSON object found in manager output:\n{text[:500]}")
    return json.loads(t[start:end + 1])


class Manager:
    def __init__(self, router: LLMRouter, tracker: TokenTracker,
                 task_type: str, model_override: Optional[str] = None):
        self.router = router
        self.tracker = tracker
        self.task_type = task_type
        self.model_override = model_override

    def plan(self, user_request: str, context: str = "") -> dict:
        prompt = (_load("manager_plan.txt")
                  .replace("{{USER_REQUEST}}", user_request)
                  .replace("{{CONTEXT}}", context or "(none)"))
        resp = self.router.call_paid(self.task_type, prompt,
                                     override=self.model_override)
        self.tracker.record("manager", resp)
        plan = _extract_json(resp.text)
        # Ensure task_type is stamped
        plan.setdefault("task_type", self.task_type)
        return plan

    def final_check(self, plan: dict, submission: dict, qa_report: dict) -> dict:
        prompt = (_load("manager_final_check.txt")
                  .replace("{{PLAN}}", json.dumps(plan, ensure_ascii=False))
                  .replace("{{SUBMISSION}}", json.dumps(submission, ensure_ascii=False))
                  .replace("{{QA_REPORT}}", json.dumps(qa_report, ensure_ascii=False)))
        resp = self.router.call_paid(self.task_type, prompt,
                                     override=self.model_override)
        self.tracker.record("manager", resp)
        return _extract_json(resp.text)
