"""Offline ownership tests. Docker and PostgreSQL are never contacted."""

import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from scripts.learning_lab import mixed_resources as mixed


class MixedResourcesTest(unittest.TestCase):
    def test_watchdog_is_detached_and_handshake_is_bounded(self):
        watcher = Mock()
        watcher.stdout, watcher.stdin = io.BytesIO(), io.BytesIO()
        with (
            patch.object(mixed.subprocess, "Popen", return_value=watcher) as launch,
            patch.object(mixed.select, "select", return_value=([], [], [])) as select,
            self.assertRaises(TimeoutError),
            mixed.owned_mixed_lab(),
        ):
            self.fail("A timed-out watchdog must not permit container creation")
        self.assertTrue(launch.call_args.kwargs["start_new_session"])
        self.assertEqual(select.call_args.args[-1], 10)
        watcher.terminate.assert_called_once()
        watcher.wait.assert_called_once_with(timeout=5)

    def test_cleanup_requires_private_owned_volume(self):
        token, cid, volume = "a" * 32, "b" * 64, "c" * 64
        name = "persea-mixed-" + token
        for fault in (None, "container", "volume", "shared", "changed"):
            with self.subTest(fault=fault):
                root = Path(tempfile.mkdtemp(prefix="persea-mixed-"))
                (root / ".owner").write_text(token)
                calls, state = [], {"stopped": False, "removed": False}

                def docker(*args, fault=fault, state=state, calls=calls, **kwargs):
                    calls.append(args)
                    if args[:2] == ("ps", "-aq") and args[2:] == ("--filter", "name=^/" + name + "$"):
                        return "" if state["removed"] else cid
                    if args[:1] == ("inspect",):
                        label = "wrong" if fault == "container" or (
                            fault == "changed" and state["stopped"]) else token
                        return json.dumps([{"Name": "/" + name, "Id": cid,
                            "Config": {"Labels": {mixed.LABEL: label}},
                            "Mounts": [{"Type": "volume", "Name": volume,
                                        "Destination": "/var/lib/postgresql/data"}]}])
                    if args[:2] == ("volume", "inspect"):
                        return json.dumps([{"Name": volume, "Driver": "local", "Scope": "local",
                            "Labels": {mixed.LABEL: "wrong" if fault == "volume" else token}}])
                    if args[:2] == ("ps", "-aq") and "volume=" + volume in args:
                        return cid + ("\n" + "d" * 64 if fault == "shared" else "")
                    if args[0] == "stop":
                        state["stopped"] = True
                        return cid
                    if args[:2] == ("rm", "-v"):
                        state["removed"] = True
                        return cid
                    if args[:2] == ("volume", "ls"):
                        return ""
                    raise AssertionError(args)

                try:
                    with patch.object(mixed, "_docker", side_effect=docker):
                        if fault:
                            with self.assertRaises(ValueError):
                                mixed.cleanup(root, token)
                            self.assertFalse(state["removed"])
                            self.assertTrue(root.exists())
                        else:
                            mixed.cleanup(root, token)
                            self.assertTrue(state["removed"])
                            self.assertFalse(root.exists())
                finally:
                    if root.exists():
                        import shutil
                        shutil.rmtree(root)


if __name__ == "__main__":
    unittest.main()
