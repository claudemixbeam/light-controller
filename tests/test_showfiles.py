import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import showfiles


class TransferTests(unittest.TestCase):
    def test_project_checkpoint_rotation_and_restore(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "config.json").write_text('{"server":{"remote_key":"private"},"fixtures":[]}')
            (root / "timelines.json").write_text('{"current":"T","shows":[{"name":"T","tracks":[]}]}')
            showfiles.checkpoint(root)
            showfiles.checkpoint(root)
            self.assertEqual(len(showfiles.project_versions(root)), 1)
            for i in range(11):
                (root / "looks.json").write_text(json.dumps([{"name": str(i), "channels":{"1":120}}]))
                showfiles.checkpoint(root, force=True)
            versions = showfiles.project_versions(root)
            self.assertEqual(len(versions), 10)
            self.assertNotIn("private", versions[0].read_text())
            with self.assertRaises(ValueError):
                showfiles.stage_version(root, "../config")
            showfiles.stage_version(root, versions[-1].stem[8:])
            showfiles.apply_pending(root)
            self.assertEqual(json.loads((root / "looks.json").read_text())[0]["name"], "1")
            self.assertIn("private", (root / "config.json").read_text())

    def test_project_waits_for_full_launch_and_keeps_machine_settings(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config = root / "config.json"
            config.write_text('{"server":{"remote_key":"local"},"fixtures":[]}')
            files = {"config.json": {"server": {"remote_key": "other"}, "fixtures": [{"id": "fx"}]},
                     "timelines.json": {"current": "Demo", "shows": [{"name": "Demo", "tracks": []}]}}
            showfiles.stage_project(root, json.dumps({"light_controller": 1, "files": files}).encode())
            self.assertEqual(json.loads(config.read_text())["fixtures"], [])
            with self.assertRaises(ValueError):
                showfiles.stage_project(root, b"{}")
            showfiles.apply_pending(root)
            self.assertEqual(json.loads(config.read_text())["server"]["remote_key"], "local")
            self.assertEqual(json.loads(config.read_text())["fixtures"], [{"id": "fx"}])
            self.assertFalse((root / "pending-project.json").exists())
            self.assertNotIn("server", showfiles.project_data(root)["files"]["config.json"])

    def test_bad_nested_data_never_replaces_existing_files(self):
        cases = {"looks.json": [{"name": "Bad", "channels": {"1": 256}}],
                 "chasers.json": [{"name": "Bad", "steps": [None]}],
                 "light_types.json": [{"key": "PAR", "label": "<b>Par</b>", "width": 1, "roles": {"dimmer": 0},
                                       "holds": [], "channels": ["Dimmer"]}],
                 "nodes.json": {"version": 1, "nodes": [None], "links": []},
                 "presets.json": {"A": {"fixtures": [{"universe": 17}]}},
                 "config.json": {"audio": {"bands": {"bass_hz": [150, 25]}}},
                 "timelines.json": {"current": "A", "shows": [{"name": "A", "tracks": [False]}]}}
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for name, invalid in cases.items():
                with self.subTest(name=name):
                    path = root / name
                    path.write_text("original")
                    source = root / "bad.show"
                    source.write_text(json.dumps({"light_controller": 1, "files": {name: invalid}}))
                    with self.assertRaises(ValueError):
                        showfiles.import_show(root, source)
                    self.assertEqual(path.read_text(), "original")
                    self.assertFalse((root / "backups").exists())

    def test_transfer_preserves_machine_settings_and_previous_copy(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config = root / "config.json"
            bundle = root / "test.show"
            config.write_text('{"server":{"remote_key":"secret"},"output":{},"fixtures":[]}')
            showfiles.export_show(root, bundle)
            self.assertNotIn("secret", bundle.read_text())
            local = '{"server":{"port":1234},"output":{"backend":"usb"}}'
            config.write_text(local)
            showfiles.import_show(root, bundle)
            self.assertEqual(json.loads(config.read_text()), {**json.loads(local), "fixtures": []})
            self.assertEqual(next((root / "backups").glob("*.json")).read_text(), local)
            for _ in range(21):
                showfiles.backup(config)
            self.assertEqual(len(list((root / "backups").glob("*.json"))), 20)

    def test_rollback_on_second_file_failure(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            bundle = root / "test.show"
            bundle.write_text('{"light_controller":1,"files":{"looks.json":[],"chasers.json":[]}}')
            looks = root / "looks.json"
            looks.write_text('[{"name":"original"}]')
            replace = showfiles.os.replace

            def fail_second(src, dest):
                if dest == root / "chasers.json":
                    raise PermissionError
                replace(src, dest)

            with mock.patch.object(showfiles.os, "replace", fail_second), self.assertRaises(PermissionError):
                showfiles.import_show(root, bundle)
            self.assertEqual(looks.read_text(), '[{"name":"original"}]')

    def test_unknown_paths_abort_before_writes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            bundle = root / "test.show"
            bundle.write_text('{"light_controller":1,"files":{"looks.json":[],"../x":{}}}')
            with self.assertRaises(ValueError):
                showfiles.import_show(root, bundle)
            self.assertFalse((root / "looks.json").exists())
