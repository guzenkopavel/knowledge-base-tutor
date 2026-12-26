import pytest

from scripts.learning_lab.database import lab_instance


def test_namespace_only_for_test_instances():
    enabled = {"LEARNING_LAB_TEST": "1"}
    assert lab_instance("lesson-tests", enabled) == "lesson-tests-v2"
    assert lab_instance("ac57-tests-check1", enabled) == "ac57-tests-v2-check1"
    assert lab_instance("lesson-tests-v2", enabled) == "lesson-tests-v2"
    assert lab_instance("demo", enabled) == "demo"
    assert lab_instance("lesson-tests", {}) == "lesson-tests"
    assert lab_instance("lesson-tests", {"LEARNING_LAB_TEST": "0"}) == "lesson-tests"


def test_namespace_is_explicit_and_validated():
    env = {"LEARNING_LAB_TEST": "1", "LEARNING_LAB_TEST_NAMESPACE": "v3"}
    assert lab_instance("lesson-tests", env) == "lesson-tests-v3"
    for value in ("", "../demo", "A", "a" * 11, "a-b"):
        with pytest.raises(ValueError):
            lab_instance("lesson-tests", {**env, "LEARNING_LAB_TEST_NAMESPACE": value})
