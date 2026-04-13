"""
llm_router.py
Routes LLM calls to paid providers (Manager) or local VPS endpoint (Sub-manager, Workers).
All providers normalize to a common call() signature.
"""
from __future__ import annotations
import os
import json
import time
from dataclasses import dataclass, field
from typing import Optional

import httpx
import yaml


@dataclass
class LLMResponse:
    text: str
    prompt_tokens: int
    completion_tokens: int
    provider: str
    model: str
    latency_s: float
    raw: dict = field(default_factory=dict)


class LLMRouter:
    def __init__(self, routing_path: str, agents_path: str):
        with open(routing_path) as f:
            self.routing = yaml.safe_load(f)
        with open(agents_path) as f:
            self.agents = yaml.safe_load(f)

    # ---------- PAID (Manager) ----------
    def call_paid(self, task_type: str, prompt: str,
                  override: Optional[str] = None) -> LLMResponse:
        """override format: 'provider/model'"""
        if override:
            provider, model = override.split("/", 1)
            cfg = {"provider": provider, "model": model,
                   "max_tokens": 2048, "temperature": 0.3}
        else:
            cfg = self.routing.get(task_type) or self.routing["default"]

        provider = cfg["provider"]
        if provider == "anthropic":
            return self._call_anthropic(cfg, prompt)
        if provider == "openai":
            return self._call_openai(cfg, prompt)
        if provider == "custom_openai_compatible":
            return self._call_openai_compatible(cfg, prompt)
        raise ValueError(f"Unknown paid provider: {provider}")

    # ---------- LOCAL (Sub-manager, Workers) ----------
    def call_local(self, prompt: str, role: str = "worker") -> LLMResponse:
        local = self.agents["local_llm"]
        role_cfg = self.agents.get(role, {})
        model = role_cfg.get("model", local["model"])
        max_tokens = role_cfg.get("max_tokens", local["max_tokens"])
        temperature = role_cfg.get("temperature", local["temperature"])

        payload = {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        headers = {"Content-Type": "application/json"}
        if local.get("api_key") and local["api_key"] != "not-needed-for-local":
            headers["Authorization"] = f"Bearer {local['api_key']}"

        t0 = time.time()
        with httpx.Client(timeout=local["timeout_s"]) as c:
            r = c.post(f"{local['base_url']}/chat/completions",
                       headers=headers, json=payload)
            r.raise_for_status()
            data = r.json()
        latency = time.time() - t0

        usage = data.get("usage", {})
        return LLMResponse(
            text=data["choices"][0]["message"]["content"],
            prompt_tokens=usage.get("prompt_tokens", 0),
            completion_tokens=usage.get("completion_tokens", 0),
            provider="local",
            model=model,
            latency_s=latency,
            raw=data,
        )

    # ---------- Provider implementations ----------
    def _call_anthropic(self, cfg, prompt) -> LLMResponse:
        key = os.environ.get(
            self.agents["paid_llm_credentials"]["anthropic_api_key_env"]
        )
        if not key:
            raise RuntimeError("ANTHROPIC_API_KEY not set")
        payload = {
            "model": cfg["model"],
            "max_tokens": cfg["max_tokens"],
            "temperature": cfg.get("temperature", 0.3),
            "messages": [{"role": "user", "content": prompt}],
        }
        t0 = time.time()
        with httpx.Client(timeout=120) as c:
            r = c.post(
                "https://api.anthropic.com/v1/messages",
                headers={
                    "x-api-key": key,
                    "anthropic-version": "2023-06-01",
                    "content-type": "application/json",
                },
                json=payload,
            )
            r.raise_for_status()
            data = r.json()
        latency = time.time() - t0
        text = "".join(
            b["text"] for b in data.get("content", []) if b.get("type") == "text"
        )
        u = data.get("usage", {})
        return LLMResponse(
            text=text,
            prompt_tokens=u.get("input_tokens", 0),
            completion_tokens=u.get("output_tokens", 0),
            provider="anthropic",
            model=cfg["model"],
            latency_s=latency,
            raw=data,
        )

    def _call_openai(self, cfg, prompt) -> LLMResponse:
        key = os.environ.get(
            self.agents["paid_llm_credentials"]["openai_api_key_env"]
        )
        if not key:
            raise RuntimeError("OPENAI_API_KEY not set")
        payload = {
            "model": cfg["model"],
            "max_tokens": cfg["max_tokens"],
            "temperature": cfg.get("temperature", 0.3),
            "messages": [{"role": "user", "content": prompt}],
        }
        t0 = time.time()
        with httpx.Client(timeout=120) as c:
            r = c.post(
                "https://api.openai.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {key}"},
                json=payload,
            )
            r.raise_for_status()
            data = r.json()
        latency = time.time() - t0
        u = data.get("usage", {})
        return LLMResponse(
            text=data["choices"][0]["message"]["content"],
            prompt_tokens=u.get("prompt_tokens", 0),
            completion_tokens=u.get("completion_tokens", 0),
            provider="openai",
            model=cfg["model"],
            latency_s=latency,
            raw=data,
        )

    def _call_openai_compatible(self, cfg, prompt) -> LLMResponse:
        # For custom gateways; expects cfg['base_url'] and cfg['api_key_env']
        key = os.environ.get(cfg.get("api_key_env", ""), "")
        payload = {
            "model": cfg["model"],
            "max_tokens": cfg["max_tokens"],
            "temperature": cfg.get("temperature", 0.3),
            "messages": [{"role": "user", "content": prompt}],
        }
        t0 = time.time()
        with httpx.Client(timeout=120) as c:
            r = c.post(
                f"{cfg['base_url']}/chat/completions",
                headers={"Authorization": f"Bearer {key}"} if key else {},
                json=payload,
            )
            r.raise_for_status()
            data = r.json()
        latency = time.time() - t0
        u = data.get("usage", {})
        return LLMResponse(
            text=data["choices"][0]["message"]["content"],
            prompt_tokens=u.get("prompt_tokens", 0),
            completion_tokens=u.get("completion_tokens", 0),
            provider=cfg["provider"],
            model=cfg["model"],
            latency_s=latency,
            raw=data,
        )
