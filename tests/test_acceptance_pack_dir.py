"""Acceptance-pack directory resolves from the script, with an env override."""

from __future__ import annotations

import importlib.util
import os
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "notes" / "acceptance-packs" / "dashscope-eval" / "run_eval.py"


def _load():
    spec = importlib.util.spec_from_file_location("acceptance_run_eval", SCRIPT)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {SCRIPT}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestAcceptancePackDir(unittest.TestCase):
    def setUp(self) -> None:
        self._saved = os.environ.get("VERIF_ACCEPTANCE_PACK_DIR")
        self._saved_pack = os.environ.get("VERIF_PACK_DIR")
        os.environ.pop("VERIF_ACCEPTANCE_PACK_DIR", None)
        self.mod = _load()

    def tearDown(self) -> None:
        if self._saved is None:
            os.environ.pop("VERIF_ACCEPTANCE_PACK_DIR", None)
        else:
            os.environ["VERIF_ACCEPTANCE_PACK_DIR"] = self._saved
        if self._saved_pack is None:
            os.environ.pop("VERIF_PACK_DIR", None)
        else:
            os.environ["VERIF_PACK_DIR"] = self._saved_pack

    def test_default_is_parent_of_script(self) -> None:
        pack = self.mod.acceptance_pack_dir()
        self.assertEqual(pack, SCRIPT.resolve().parent.parent)
        self.assertTrue((pack / "stretch-retrieved.txt").is_file())
        self.assertTrue((pack / "scl-retrieved.txt").is_file())
        self.assertTrue((pack / "nack-retrieved.txt").is_file())

    def test_env_override_absolute(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            os.environ["VERIF_ACCEPTANCE_PACK_DIR"] = td
            self.assertEqual(self.mod.acceptance_pack_dir(), Path(td).resolve())

    def test_env_override_relative_to_cwd(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            os.environ["VERIF_ACCEPTANCE_PACK_DIR"] = "packs"
            cwd = os.getcwd()
            try:
                os.chdir(td)
                self.assertEqual(self.mod.acceptance_pack_dir(), Path(td, "packs").resolve())
            finally:
                os.chdir(cwd)

    def test_blank_override_uses_script_location(self) -> None:
        os.environ["VERIF_ACCEPTANCE_PACK_DIR"] = "   "
        self.assertEqual(self.mod.acceptance_pack_dir(), SCRIPT.resolve().parent.parent)

    def test_verif_pack_dir_is_not_the_override(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            os.environ["VERIF_PACK_DIR"] = td
            os.environ.pop("VERIF_ACCEPTANCE_PACK_DIR", None)
            self.assertEqual(self.mod.acceptance_pack_dir(), SCRIPT.resolve().parent.parent)
            self.assertNotEqual(self.mod.acceptance_pack_dir(), Path(td).resolve())
