"""Manage opt-in learning-lab resources for the entire pytest session."""

import os


def pytest_configure(config):
    if os.getenv("LEARNING_LAB_TEST") == "1" or os.getenv("LEARNING_LAB_BOOTSTRAP_TEST") == "1":
        from scripts.learning_lab.pytest_resources import active_root, start_watchdog

        if active_root() is None:
            start_watchdog()


def pytest_unconfigure(config):
    from scripts.learning_lab.pytest_resources import stop_watchdog

    stop_watchdog()
