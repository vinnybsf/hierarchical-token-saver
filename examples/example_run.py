"""
example_run.py - End-to-end demonstration.

Before running:
    export ANTHROPIC_API_KEY=sk-ant-...
    # Make sure your VPS DeepSeek endpoint is reachable at the URL in config/agents.yaml

Run:
    python examples/example_run.py
"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

cmd = [
    sys.executable, str(ROOT / "scripts" / "orchestrator.py"),
    "--task-type", "cnc_process_doc",
    "--input",
    "Draft a 4-section process document for an aluminum profile CNC cell: "
    "1) process flow overview, 2) cycle-time breakdown template, "
    "3) operator checklist, 4) preventive maintenance schedule. "
    "Target audience: plant managers evaluating throughput.",
    "--workers", "3",
    "--max-qa-retries", "2",
]
subprocess.run(cmd, check=False)
