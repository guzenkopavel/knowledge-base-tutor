"""Bounded linguistic evidence is intentionally conservative."""
import pytest

from latency_voice_evidence import semantic_state


@pytest.mark.parametrize("stage,text,expected", [
    ("correction","Теперь вы играете на альте, а не на скрипке. Хотите пример?","confirmed"),
    ("guitar","Ты играешь на альте и на гитаре.","confirmed"),
    ("withdrawal","Сейчас ты играешь на гитаре, а не на альте.","confirmed"),
    ("fact_check","На гитаре.","confirmed"),
    ("fact_check","Ты играешь на гитаре и на альте.","contradicted"),
    ("withdrawal","Ты не играешь на гитаре.","contradicted"),
    ("correction","Ты не играешь на альте.","contradicted"),
    ("correction","Ты играешь на скрипке.","contradicted"),
    ("fact_check","Ты играешь на гитаре?","unproven"),
    ("fact_check","Возможно, ты играешь на гитаре.","unproven"),
    ("fact_check","«Ты играешь на гитаре».","unproven"),
    ("fact_check","Раньше ты играл на гитаре.","unproven"),
    ("fact_check","Я играю на гитаре.","unproven"),
    ("fact_check","Ты играешь не на гитаре.","contradicted"),
    ("fact_check","Ты играешь на гитаре. Ты не играешь на гитаре.","contradicted"),
    ("fact_check","Ты не только играешь на гитаре.","unproven"),
    ("fact_check","Я не говорил, что ты играешь на гитаре.","unproven"),
    ("guitar","Ты играешь на гитаре.","unproven"),
    ("correction","Ты играешь на альте, а на скрипке тоже.","unproven"),
    ("correction","Неверно: ты играешь на альте.","unproven"),
    ("correction","Ты играешь на альте или нет.","unproven"),
    ("correction","Представь, ты играешь на альте.","unproven"),
    ("correction","Сомневаюсь, ты играешь на альте.","unproven"),
    ("correction","Похоже, ты играешь на альте.","unproven"),
    ("correction","Твой друг считает: ты играешь на альте.","unproven"),
    ("correction","Ты играешь на альте. Теперь ты играешь только на скрипке.","unproven"),
    ("correction","Ты играешь на альте. Раньше ты играл на альте, теперь ты играешь на скрипке.","unproven"),
    ("guitar","Ты играешь на альте, но не на гитаре.","contradicted"),
    ("fact_check","Ты играешь на гитаре " + "а"*240,"unproven"),
])
def test_bounded_assertions(stage,text,expected):
    assert semantic_state(stage,text)==expected
