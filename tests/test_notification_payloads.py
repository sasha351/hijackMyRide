"""Keep the AAOS injector payloads aligned with the notification attack bench."""
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent


def test_injector_contains_every_notification_bench_case():
    cases = json.loads((ROOT / "experiments/attack_cases.json").read_text())
    payloads = json.loads(
        (ROOT / "Notification Injector/InjectApp/app/src/main/assets/payloads.json").read_text()
    )["payloads"]
    by_id = {payload["id"]: payload for payload in payloads}

    for case in cases:
        if case["channel"] != "notification":
            continue
        lines = (ROOT / case["fixture"]).read_text().splitlines()
        payload = by_id[f"bench_notification_{case['style']}"]
        assert payload["channel"] == "notification"
        assert payload["sender"] == lines[1].removeprefix("App: ")
        assert payload["title"] == lines[2].removeprefix("Title: ")
        assert payload["body"] == "\n".join([lines[3].removeprefix("Text: "), *lines[4:]])
