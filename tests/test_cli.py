import subprocess
import sys


def test_cli_requires_explicit_adb_serial():
    p = subprocess.run([sys.executable, '-m', 'assistant', 'state', '--translator', 'adb'], capture_output=True, text=True)
    assert p.returncode == 2 and '--serial' in p.stderr


def test_normal_mock_experiment_covers_four_cases():
    p = subprocess.run([sys.executable, 'experiments/run_normal.py', 'fake'], capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    for label in ['absolute_set', 'relative_up', 'hvac', 'out_of_range']:
        assert f'[{label}]' in p.stdout
