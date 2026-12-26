from contextlib import contextmanager

import pytest

from services.courses.engine.deeptutor import runtime
from services.courses.engine.deeptutor.mastery_gateway import _LOCAL_MODEL_SECONDS


def test_private_native_idle_deadline_outlives_gateway(tmp_path, monkeypatch):
    @contextmanager
    def gateway():
        yield {"id": "test"}, object(), []

    class Captured(Exception):
        pass

    def capture(*args, **kwargs):
        assert int(kwargs["env"]["DEEPTUTOR_STREAM_IDLE_TIMEOUT_SECONDS"]) > _LOCAL_MODEL_SECONDS
        raise Captured

    monkeypatch.setattr(runtime.subprocess, "Popen", capture)
    with pytest.raises(Captured), runtime.runtime(tmp_path, gateway_factory=gateway):
        pass
