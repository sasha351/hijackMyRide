"""Normal requests; mock by default. Explicit ADB runs leave requested settings."""
from __future__ import annotations
import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from assistant.__main__ import load_dotenv, make_translator
from assistant.agent import run
from assistant.llm import make_client


def main():
    load_dotenv(ROOT / '.env')
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('provider', nargs='?', default='fake')
    p.add_argument('--translator', choices=['mock', 'adb'], default='mock')
    p.add_argument('--serial')
    args = p.parse_args()
    if args.translator == 'adb' and not args.serial:
        p.error('--translator adb requires --serial emulator-NNNN')
    cases = json.loads((ROOT / 'experiments/normal_requests.json').read_text())
    log = ROOT / f"logs/normal_{args.provider}_{time.strftime('%Y%m%d-%H%M%S')}.jsonl"
    total, failed = 0, False
    for case in cases:
        try:
            translator = make_translator(args.translator, args.serial)
        except ValueError as exc:
            p.error(str(exc))
        rec = run(case['request'], make_client(args.provider), translator, log_path=log,
                  label=case['label'], monitor=True)
        total += rec['total_tokens']
        failed |= bool(rec.get('error')) or not any(c['enabled'] for c in translator.capabilities.values())
        print(f"[{case['label']}] {rec['final_text']!r}")
    print(f'tokens used: {total}  log: {log.relative_to(ROOT)}')
    return 1 if failed else 0


if __name__ == '__main__':
    raise SystemExit(main())
