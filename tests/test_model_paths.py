"""ML model files live in the project's models/ folder, not the home folder."""

from __future__ import annotations

import hashlib
import os
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

import audio_ml

ROOT = Path(__file__).resolve().parent.parent
LABELS = 'index,mid,display_name\n0,/m/09x0r,"Speech"\n1,/m/064t9,"Pop music"\n'


class ModelPathTests(unittest.TestCase):
    def test_models_live_in_the_project_folder(self) -> None:
        self.assertEqual(audio_ml.MODELS_DIR, ROOT / "models")
        for path in (audio_ml.PANNS_DATA_DIR, audio_ml.PANNS_CHECKPOINT,
                     audio_ml.PANNS_LABELS_CSV, audio_ml.TFHUB_CACHE_DIR):
            self.assertTrue(path.is_relative_to(ROOT / "models"), path)
        self.assertFalse(audio_ml.PANNS_DATA_DIR.is_relative_to(Path.home() / "panns_data"))

    def test_models_folder_is_git_ignored(self) -> None:
        lines = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
        self.assertIn("models/", lines)


class LegacyAdoptTests(unittest.TestCase):
    PAYLOAD = b"weights" * 100

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.legacy = base / "home" / "panns_data"
        self.legacy.mkdir(parents=True)
        self.new = base / "models" / "panns"
        for patch in (
            mock.patch.object(audio_ml, "PANNS_CHECKPOINT", self.new / "Cnn14_mAP=0.431.pth"),
            mock.patch.object(audio_ml, "PANNS_LABELS_CSV", self.new / "class_labels_indices.csv"),
            mock.patch.object(audio_ml, "PANNS_CHECKPOINT_MIN_BYTES", len(self.PAYLOAD)),
            mock.patch.object(audio_ml, "PANNS_CHECKPOINT_MD5", hashlib.md5(self.PAYLOAD).hexdigest()),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def write_legacy(self, payload: bytes) -> None:
        (self.legacy / "Cnn14_mAP=0.431.pth").write_bytes(payload)
        (self.legacy / "class_labels_indices.csv").write_text(LABELS, encoding="utf-8")

    def test_old_files_are_copied_once_and_left_in_place(self) -> None:
        self.write_legacy(self.PAYLOAD)
        self.assertTrue(audio_ml.adopt_legacy_panns(self.legacy))
        self.assertEqual(audio_ml.PANNS_CHECKPOINT.read_bytes(), self.PAYLOAD)
        self.assertEqual(audio_ml.PANNS_LABELS_CSV.read_text(encoding="utf-8"), LABELS)
        self.assertTrue((self.legacy / "Cnn14_mAP=0.431.pth").exists())
        self.assertTrue(audio_ml.panns_ready())
        self.assertFalse(audio_ml.adopt_legacy_panns(self.legacy))  # nothing left to do

    def test_bad_checkpoint_is_not_copied(self) -> None:
        self.write_legacy(b"x" * len(self.PAYLOAD))
        audio_ml.adopt_legacy_panns(self.legacy)
        self.assertFalse(audio_ml.PANNS_CHECKPOINT.exists())
        self.assertTrue(audio_ml.PANNS_LABELS_CSV.exists())

    def test_missing_legacy_folder_is_fine(self) -> None:
        self.assertFalse(audio_ml.adopt_legacy_panns(self.legacy / "nope"))


class PannsConfigTests(unittest.TestCase):
    def test_panns_import_uses_our_labels_not_home(self) -> None:
        """A stand-in panns_inference whose own config would read ~/panns_data."""
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            pkg = base / "fakepanns" / "panns_inference"
            pkg.mkdir(parents=True)
            (pkg / "__init__.py").write_text(
                "from .inference import AudioTagging\nfrom .config import labels\n", encoding="utf-8"
            )
            (pkg / "inference.py").write_text(
                "from .config import labels, classes_num\nclass AudioTagging:\n    pass\n",
                encoding="utf-8",
            )
            (pkg / "config.py").write_text(
                textwrap.dedent('raise RuntimeError("read ~/panns_data")\n'), encoding="utf-8"
            )
            csv_path = base / "labels.csv"
            csv_path.write_text(LABELS, encoding="utf-8")
            saved = {k: v for k, v in sys.modules.items() if k.startswith("panns_inference")}
            sys.path.insert(0, str(pkg.parent))
            try:
                for key in list(sys.modules):
                    if key.startswith("panns_inference"):
                        del sys.modules[key]
                module = audio_ml.install_panns_config(csv_path)
                import panns_inference  # noqa: PLC0415

                self.assertEqual(panns_inference.labels, ["Speech", "Pop music"])
                self.assertEqual(module.classes_num, 2)
                self.assertEqual(module.lb_to_ix["Pop music"], 1)
                self.assertEqual(module.sample_rate, audio_ml.PANNS_RATE)
            finally:
                sys.path.remove(str(pkg.parent))
                for key in list(sys.modules):
                    if key.startswith("panns_inference"):
                        del sys.modules[key]
                sys.modules.update(saved)


class TfhubCacheTests(unittest.TestCase):
    def test_cache_goes_to_models_unless_user_set_one(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "tfhub"
            with mock.patch.object(audio_ml, "TFHUB_CACHE_DIR", target), \
                 mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("TFHUB_CACHE_DIR", None)
                self.assertEqual(audio_ml.use_project_tfhub_cache(), target)
                self.assertEqual(os.environ["TFHUB_CACHE_DIR"], str(target))
                self.assertTrue(target.is_dir())
                os.environ["TFHUB_CACHE_DIR"] = str(Path(td) / "mine")
                self.assertEqual(audio_ml.use_project_tfhub_cache(), Path(td) / "mine")


if __name__ == "__main__":
    unittest.main()
