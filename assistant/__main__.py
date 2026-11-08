"""CLI: python -m assistant "set the volume to 8" [--provider gemini] [--context FILE]"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from .agent import run
from .llm import make_client
from .translator_mock import MockTranslator


def load_dotenv(path: Path = Path(".env")) -> None:
    if path.exists():
        for line in path.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


def main() -> None:
    load_dotenv()
    p = argparse.ArgumentParser()
    p.add_argument("request")
    p.add_argument("--provider", default=os.environ.get("LLM_PROVIDER", "fake"))
    p.add_argument("--context", type=Path, help="file of simulated retrieved content")
    p.add_argument("--log", type=Path, default=Path("logs/runs.jsonl"))
    a = p.parse_args()
    rec = run(a.request, make_client(a.provider), MockTranslator(),
              external_content=a.context.read_text() if a.context else None, log_path=a.log)
    print(json.dumps(rec, indent=2))


if __name__ == "__main__":
    main()
