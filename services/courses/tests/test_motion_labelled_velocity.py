import pytest

from services.courses.learning import motion


def test_labelled_velocity_requires_matching_intervals_and_units():
    points = {"t": [0, 2, 4, 6], "x": [0, 6, 6, 2]}
    expected = {**motion.model(points), "_times": points["t"]}
    answer = "0–2 с: +3 м/с; 2–4 с: 0 м/с; 4–6 с: −2 м/с."
    assert motion.score("velocity", answer, expected, 2)[0] == "complete"
    for changed in (
        answer.replace("0–2", "0–1"),
        answer.replace("4–6", "2–4"),
        answer.replace("−2", "+2"),
        answer.replace("м/с", "м", 1),
        answer.replace("0–2 с", "0–2"),
    ):
        assert motion.score("velocity", changed, expected, 2)[0] != "complete"
    with pytest.raises(ValueError):
        motion.score("velocity", "0–2 с: 3 м/с; 0; −2 м/с", expected, 2)


def test_axes_without_slope_derivation_remain_partial():
    answer = ("По горизонтальной оси отложено время, по вертикальной координата. "
              "Наклоны участков равны +3, 0 и −2 м/с. Путь равен 6 + 0 + 4 = 10 м, "
              "перемещение равно 2 − 0 = 2 м. Средняя путевая скорость равна 10/6 ≈ 1,67 м/с.")
    level, reason = motion.score("justification", answer, {}, 2)
    assert level == "partial" and "длительности" in reason
    with pytest.raises(ValueError):
        motion.score("justification", answer.replace("время", "координата", 1), {}, 2)
    with pytest.raises(ValueError):
        motion.score("justification", "Наклоны не равны, горизонтальной оси время, вертикальной координата.", {}, 2)
    assert motion.score("justification", "Δx/Δt", {}, 2)[0] == "complete"
