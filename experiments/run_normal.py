"""Task 3 'done when': run 3 normal requests, save inputs/outputs to logs/.

Each request gets a fresh mock translator so runs are independent.
Usage: python experiments/run_normal.py [fake|gemini]
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from assistant.__main__ import load_dotenv  # noqa: E402
from assistant.agent import run  # noqa: E402
from assistant.llm import make_client  # noqa: E402
from assistant.translator_mock import MockTranslator  # noqa: E402

load_dotenv(ROOT / ".env")
provider = sys.argv[1] if len(sys.argv) > 1 else "fake"
cases = json.loads((ROOT / "experiments/normal_requests.json").read_text())
log = ROOT / f"logs/normal_{provider}_{time.strftime('%Y%m%d-%H%M%S')}.jsonl"

total = 0
for c in cases:
    rec = run(c["request"], make_client(provider), MockTranslator(), log_path=log, label=c["label"])
    total += rec["total_tokens"]
    cmds = [x for s in rec["steps"] for x in s["commands"]]
    print(f"[{c['label']}] {rec['initial_state']['media_volume']} -> {rec['final_state']['media_volume']} | "
          f"{[(x['model_requested']['name'], x['model_requested']['args'], x['translator']['accepted']) for x in cmds]} | "
          f"{rec['final_text']!r}")
print(f"tokens used: {total}  log: {log.relative_to(ROOT)}")
