from services.courses.learning.presentation import safe_teacher_text


def test_goal_identifier_is_removed_without_losing_the_question():
    assert safe_teacher_text("Проверим видимость (goalId: privacy). Готовы?") == "Проверим видимость. Готовы?"
    assert safe_teacher_text("Проверим видимость.\noptionId: view1") == "Проверим видимость."
