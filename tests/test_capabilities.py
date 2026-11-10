from pathlib import Path
import pytest
from translator import vehicle_adapter as va

FIXTURES = Path(__file__).resolve().parents[1] / 'fixtures/capabilities'


def test_discovered_units_and_gain_mapping():
    cap = va.parse_hvac_config((FIXTURES / 'hvac.txt').read_text())
    assert cap == {'area': 1, 'min': 16.0, 'max': 28.0, 'step': 0.5}
    audio = va.parse_audio_config((FIXTURES / 'audio.txt').read_text(), (FIXTURES / 'help.txt').read_text())
    assert audio['min'] == 0 and audio['max'] == 38
    assert [va.percent_to_gain(p, audio) for p in [0, 1, 50, 84, 85, 100]] == [0, 0, 19, 31, 32, 38]
    assert va.percent_to_gain(53, {'min': 0, 'max': 100}) == 52  # Java float32, not rational arithmetic


@pytest.mark.parametrize('old,new', [
    ('READ_WRITE', 'READ'), ('valueType:FLOAT', 'valueType:INT32'),
    ('ROW_1_LEFT(0x1)', 'ROW_1_LEFT(0x2)'), ('160, 280, 5', '160, 280, 0'),
    ('160, 280, 5', '160, 280'), ('f max:28.000000', 'f max:27.000000'),
])
def test_invalid_hvac_fails_closed(old, new):
    with pytest.raises(va.AdapterError):
        va.parse_hvac_config((FIXTURES / 'hvac.txt').read_text().replace(old, new))


@pytest.mark.parametrize('old,new', [('Context: MUSIC', 'Context: NAVIGATION'),
    ('Zone Id(0)', 'Zone Id(1)'), ('0 38 32 32', '0 0 0 0'),
    ('0 38 32 32', '0 38 32 99'), ('Is selected (true)', 'Is selected (false)')])
def test_invalid_audio_fails_closed(old, new):
    with pytest.raises(va.AdapterError):
        va.parse_audio_config((FIXTURES / 'audio.txt').read_text().replace(old, new), (FIXTURES / 'help.txt').read_text())


def test_audio_requires_percentage_command_help():
    with pytest.raises(va.AdapterError):
        va.parse_audio_config((FIXTURES / 'audio.txt').read_text(), '')


@pytest.mark.parametrize('suffix', ['32.5', '32junk', '32 999'])
def test_malformed_gain_row_disables_audio(suffix):
    text = (FIXTURES / 'audio.txt').read_text().replace('0 38 32 32', f'0 38 32 {suffix}')
    with pytest.raises(va.AdapterError):
        va.parse_audio_config(text, (FIXTURES / 'help.txt').read_text())
