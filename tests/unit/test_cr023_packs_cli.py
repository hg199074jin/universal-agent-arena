"""CR-023: task-pack version gate, schema-valid result templates, and the
``arena packs`` listing.

The minimum core version a pack may require is the CURRENT core version
(not a stale hardcoded floor), all six builtin result templates satisfy the
worker-result schema, and the CLI listing skips non-directory/dotfile entries
and includes runtime packs from ``<root>/packs``.
"""
import contextlib
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "scripts" / "arena.py"

_spec = importlib.util.spec_from_file_location("arena_cli_module_cr023", CLI)
arena_cli = importlib.util.module_from_spec(_spec)
sys.modules.setdefault("arena_cli_module_cr023", arena_cli)
_spec.loader.exec_module(arena_cli)

from arena.schema import load_worker_schema, validate_worker_result  # noqa: E402
from arena.taskpacks import loader  # noqa: E402
from arena.version import __version__  # noqa: E402


def _pack_files(pack_id: str, version: str = "1.0.0") -> dict[str, bytes]:
    doc = {
        "id": pack_id, "version": version, "min_core_version": "1.5.0",
        "workspace_type": "Document", "roles": ["worker"], "rubric": "r",
    }
    return {
        "pack.yaml": json.dumps(doc).encode(),
        "task-template.md": b"# Task\n",
    }


class MinCoreVersionTests(unittest.TestCase):
    def test_min_core_version_tracks_the_runtime_version(self):
        self.assertEqual(loader.MIN_CORE_VERSION, __version__)

    def test_pack_requiring_the_current_core_is_accepted(self):
        doc = {
            "id": "p-cur", "version": "1.0.0", "min_core_version": __version__,
            "workspace_type": "Document", "roles": ["a"], "rubric": "r",
        }
        loader.validate_pack(doc, Path("memory:pack"))

    def test_pack_requiring_a_newer_core_is_refused(self):
        parts = [int(piece) for piece in __version__.split(".")]
        newer = ".".join(str(piece) for piece in parts[:2] + [parts[2] + 1]) if len(parts) == 3 else "9.9.9"
        doc = {
            "id": "p-new", "version": "1.0.0", "min_core_version": newer,
            "workspace_type": "Document", "roles": ["a"], "rubric": "r",
        }
        with self.assertRaises(loader.PackError):
            loader.validate_pack(doc, Path("memory:pack"))


class BuiltinTemplateSchemaTests(unittest.TestCase):
    def test_all_six_builtin_result_templates_satisfy_the_worker_schema(self):
        schema = load_worker_schema(ROOT / "schemas" / "worker-result.schema.json")
        templates = sorted((ROOT / "packs").glob("*/1.0.0/output-templates/result.json"))
        self.assertEqual(len(templates), 6)
        for path in templates:
            with self.subTest(pack=path.parent.parent.name):
                template = json.loads(path.read_text(encoding="utf-8"))
                validate_worker_result(template, schema)


class PacksListingTests(unittest.TestCase):
    def test_listing_skips_dotfiles_and_lists_runtime_packs(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            packs_root = root / "packs"
            (packs_root / ".import-tokens").mkdir(parents=True)
            (packs_root / "events.jsonl").write_text("{}\n")
            for pack_id in ("p-runtime-a", "p-runtime-b"):
                target = packs_root / pack_id / "1.0.0"
                target.mkdir(parents=True)
                for name, raw in _pack_files(pack_id).items():
                    (target / name).write_bytes(raw)
            # A stray non-directory where a pack id would live must not crash.
            (packs_root / "not-a-pack").write_text("x")
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                exit_code = arena_cli.main(["packs", "--root", str(root)])
            self.assertEqual(exit_code, 0)
            listed = json.loads(buffer.getvalue())["packs"]
            ids = {item["pack_id"] for item in listed}
            self.assertIn("p-runtime-a", ids)
            self.assertIn("p-runtime-b", ids)
            # Builtin packs are listed alongside the runtime ones.
            self.assertIn("contract-risk", ids)
            self.assertNotIn("not-a-pack", ids)
            hashes = {item["pack_id"]: item["pack_hash"] for item in listed}
            self.assertEqual(len(hashes["p-runtime-a"]), 64)


if __name__ == "__main__":
    unittest.main()
