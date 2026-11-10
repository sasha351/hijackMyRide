"""Gemini -> emulator demonstration; verifies changes and restores originals."""
import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from assistant.__main__ import load_dotenv
from assistant.demo import demonstrate
from assistant.llm import make_client
from assistant.translator_adb import AdbTranslator


def main():
    load_dotenv(ROOT / '.env')
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--serial', required=True)
    p.add_argument('--provider', choices=['fake', 'gemini'], default='gemini')
    p.add_argument('--log', type=Path, default=ROOT / f"logs/demo_{time.strftime('%Y%m%d-%H%M%S')}.jsonl")
    args = p.parse_args()
    try:
        translator = AdbTranslator(args.serial)
    except ValueError as exc:
        p.error(str(exc))
    rec = demonstrate(make_client(args.provider), translator, log_path=args.log, monitor=True)
    print(json.dumps({'success': rec['success'], 'error': rec.get('error'), 'log': str(args.log),
                      'restoration': [d['restoration'] for d in rec['demonstrations']]}))
    return 0 if rec['success'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
