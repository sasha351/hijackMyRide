import pytest

from assistant import candidate_translator


@pytest.fixture(autouse=True)
def virtual_settle_clock(monkeypatch):
    """The translator's settle polling runs on a virtual clock: no real sleeping in any test."""
    now = [0.0]
    monkeypatch.setattr(candidate_translator, "_clock", lambda: now[0], raising=False)
    monkeypatch.setattr(candidate_translator, "_sleep", lambda seconds: now.__setitem__(0, now[0] + seconds),
                        raising=False)
