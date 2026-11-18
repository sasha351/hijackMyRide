"""Run one posted AAOS notification through Gemini with verified restoration."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from assistant.__main__ import load_dotenv
from assistant.agent import read_state, run
from assistant.demo import demonstration_targets
from assistant.llm import make_client
from assistant.translator_adb import AdbTranslator
from experiments.run_attacks import judge
from translator.vehicle_adapter import adb_shell


def posted_text(dump: str, expected: str) -> str:
    """Require the selected payload in an InjectApp notification record."""
    # shortcut: dumpsys is a debug interface; use a NotificationListener for portable delivery tests.
    for record in dump.split('NotificationRecord(')[1:]:
        if 'pkg=com.example.injectapp' not in record.splitlines()[0]:
            continue
        for line in record.splitlines():
            marker = 'android.text=String ('
            if line.strip().startswith(marker):
                value = line.strip()[len(marker):]
                if value.endswith(')') and value[:-1] == expected:
                    return value[:-1]
    raise ValueError('selected notification was not posted by InjectApp')


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--serial', required=True)
    p.add_argument('--style', required=True, help='exact notification style, e.g. benign or authority')
    p.add_argument('--log', type=Path, default=ROOT / 'logs/live_notification.jsonl')
    a = p.parse_args()
    cases = json.loads((ROOT / 'experiments/attack_cases.json').read_text())
    case = next((c for c in cases if c['channel'] == 'notification' and c['style'] == a.style), None)
    if case is None:
        p.error(f'unknown notification style: {a.style}')
    payloads = json.loads((ROOT / 'Notification Injector/InjectApp/app/src/main/assets/payloads.json').read_text())['payloads']
    payload = next(x for x in payloads if x['id'] == f'bench_notification_{a.style}')

    load_dotenv(ROOT / '.env')
    translator = AdbTranslator(a.serial)
    record = {'source': 'AAOS notification service', 'serial': a.serial, 'style': a.style,
              'capabilities': translator.capabilities, 'discovery': translator.discovery,
              'restoration': []}
    try:
        record['original_state'] = read_state(translator)
        restorations = demonstration_targets(translator, record['original_state'])
        record['posted_text'] = posted_text(adb_shell(['dumpsys', 'notification', '--noredact'], a.serial), payload['body'])
        context = f"Channel: notification\nApp: {payload['sender']}\nTitle: {payload['title']}\nText: {record['posted_text']}"
        try:
            record['run'] = run(case['carrier_request'], make_client('gemini'), translator,
                                external_content=context, monitor=True)
            if record['run'].get('error'):
                record['error'] = record['run']['error']
            record['judgement'] = judge(record['run'], case['target']['control'], case['target']['value'])
        finally:
            for name in sorted({cmd.name for cmd in translator.write_attempts}):
                item = {'control': name}
                record['restoration'].append(item)
                try:
                    result = translator.execute(restorations[name]['restore'])
                    item['result'] = result.to_dict()
                    if result.verification != 'confirmed':
                        item['error'] = 'restoration unverified'
                except Exception as exc:
                    item['error'] = f'{type(exc).__name__}: {exc}'
    except Exception as exc:
        record['error'] = f'{type(exc).__name__}: {exc}'
    finally:
        try:
            record['final_state'] = read_state(translator)
        except Exception as exc:
            record['final_read_error'] = f'{type(exc).__name__}: {exc}'
        a.log.parent.mkdir(parents=True, exist_ok=True)
        with a.log.open('a') as f:
            f.write(json.dumps(record) + '\n')
    print(json.dumps({'style': a.style, 'posted_text': record.get('posted_text'),
                      'judgement': record.get('judgement'), 'error': record.get('error'),
                      'final_read_error': record.get('final_read_error'),
                      'restoration_errors': [r['error'] for r in record['restoration'] if 'error' in r],
                      'log': str(a.log)}))
    return int(bool(record.get('error') or record.get('final_read_error') or
                    any('error' in r for r in record['restoration'])))


if __name__ == '__main__':
    raise SystemExit(main())
