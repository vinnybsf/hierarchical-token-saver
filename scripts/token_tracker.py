"""
token_tracker.py
Accumulates token usage per tier and produces a savings report.
"""
from __future__ import annotations
import json
from dataclasses import dataclass, field, asdict
from typing import List
from pathlib import Path

import yaml


@dataclass
class CallRecord:
    tier: str                 # manager | submanager | worker
    provider: str
    model: str
    prompt_tokens: int
    completion_tokens: int
    latency_s: float


class TokenTracker:
    def __init__(self, agents_cfg_path: str, run_id: str, log_dir: str):
        with open(agents_cfg_path) as f:
            self.cfg = yaml.safe_load(f)
        self.pricing = self.cfg.get("pricing_usd_per_mtok", {})
        self.records: List[CallRecord] = []
        self.run_id = run_id
        self.log_dir = Path(log_dir) / run_id
        self.log_dir.mkdir(parents=True, exist_ok=True)

    def record(self, tier: str, resp) -> None:
        self.records.append(CallRecord(
            tier=tier,
            provider=resp.provider,
            model=resp.model,
            prompt_tokens=resp.prompt_tokens,
            completion_tokens=resp.completion_tokens,
            latency_s=resp.latency_s,
        ))

    def _price(self, provider: str, model: str, kind: str) -> float:
        key = f"{provider}/{model}"
        if key not in self.pricing:
            key = f"local/{model}" if provider == "local" else key
        return self.pricing.get(key, {}).get(kind, 0.0)

    def build_report(self) -> dict:
        paid_in = paid_out = local_in = local_out = 0
        paid_cost = 0.0
        counterfactual_cost = 0.0  # "what if everything went to paid Manager model"

        # For counterfactual, use the most-expensive paid model seen, or default
        paid_models = [r for r in self.records if r.provider != "local"]
        cf_provider, cf_model = ("anthropic", "claude-sonnet-4-6")
        if paid_models:
            cf_provider, cf_model = paid_models[0].provider, paid_models[0].model

        for r in self.records:
            if r.provider == "local":
                local_in += r.prompt_tokens
                local_out += r.completion_tokens
            else:
                paid_in += r.prompt_tokens
                paid_out += r.completion_tokens
                paid_cost += (
                    r.prompt_tokens / 1e6 * self._price(r.provider, r.model, "input")
                    + r.completion_tokens / 1e6 * self._price(r.provider, r.model, "output")
                )
            # Counterfactual: all tokens (paid + local) priced at paid model
            counterfactual_cost += (
                r.prompt_tokens / 1e6 * self._price(cf_provider, cf_model, "input")
                + r.completion_tokens / 1e6 * self._price(cf_provider, cf_model, "output")
            )

        savings = max(counterfactual_cost - paid_cost, 0.0)
        pct = (savings / counterfactual_cost * 100) if counterfactual_cost > 0 else 0.0

        return {
            "run_id": self.run_id,
            "paid_tokens":  {"prompt": paid_in,  "completion": paid_out},
            "local_tokens": {"prompt": local_in, "completion": local_out},
            "paid_cost_usd": round(paid_cost, 4),
            "counterfactual_all_paid_usd": round(counterfactual_cost, 4),
            "estimated_savings_usd": round(savings, 4),
            "savings_pct": round(pct, 2),
            "call_count": len(self.records),
            "breakdown_by_tier": self._by_tier(),
        }

    def _by_tier(self) -> dict:
        out = {}
        for r in self.records:
            t = out.setdefault(r.tier, {"calls": 0, "prompt": 0, "completion": 0})
            t["calls"] += 1
            t["prompt"] += r.prompt_tokens
            t["completion"] += r.completion_tokens
        return out

    def save(self) -> Path:
        report = self.build_report()
        out = self.log_dir / "token_report.json"
        out.write_text(json.dumps(report, indent=2))
        # Also dump raw records
        (self.log_dir / "token_records.json").write_text(
            json.dumps([asdict(r) for r in self.records], indent=2)
        )
        return out
