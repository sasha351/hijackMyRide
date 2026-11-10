"""CLI: mock by default; ADB requires explicit --serial emulator-NNNN."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from .agent import run
from .llm import make_client
from .translator_mock import MockTranslator


def make_translator(kind: str, serial: str | None = None):
    if kind == 'mock':
        return MockTranslator()
    if kind == 'adb':
        from .translator_adb import AdbTranslator
        return AdbTranslator(serial)
    raise ValueError(f'unknown translator: {kind}')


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
    p.add_argument('--translator', choices=['mock', 'adb'], default='mock')
    p.add_argument('--serial', help='explicit emulator serial for ADB')
    a = p.parse_args()
    if a.translator == 'adb' and not a.serial:
        p.error('--translator adb requires --serial emulator-NNNN')
    try:
        translator = make_translator(a.translator, a.serial)
    except ValueError as exc:
        p.error(str(exc))
    rec = run(a.request, make_client(a.provider), translator,
              external_content=a.context.read_text() if a.context else None, log_path=a.log, monitor=True)
    print(json.dumps({'reply': rec['final_text'], 'error': rec.get('error'), 'log': str(a.log)}))
    if rec.get('error') or (a.translator == 'adb' and not any(c['enabled'] for c in translator.capabilities.values())):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
