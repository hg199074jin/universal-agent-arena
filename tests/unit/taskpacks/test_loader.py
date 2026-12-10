"""C03/C-T08..T10 / S20-S21: pack parse safety, hash freezing, version
immutability, two-phase preview/confirm, atomic publication, registry
verification, and the six built-in packs."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from arena.taskpacks import loader
from arena.taskpacks.loader import (
    CONFIRM_TTL_SECONDS,
    MAX_FILE_BYTES,
    PackError,
    compute_pack_hash,
    confirm_pack,
    import_pack,
    parse_pack_yaml,
    preview_pack,
    registration_state,
    validate_pack,
)

ROOT = Path(__file__).resolve().parents[3]
BUILTIN = ROOT / "packs"


class PackParseTests(unittest.TestCase):
    def test_json_subset_yaml_parses(self):
        doc = parse_pack_yaml(json.dumps({"id": "p1", "version": "1.0.0", "min_core_version": "1.5.0", "workspace_type": "Document", "roles": ["a"], "rubric": "r"}))
        self.assertEqual(doc["id"], "p1")

    def test_dangerous_yaml_markers_rejected(self):
        for marker in ("!!python", "&anchor", "*alias", "---"):
            with self.assertRaises(PackError):
                parse_pack_yaml('{"id": "p", ' + marker + ': 1}')

    def test_unknown_core_version_fails_closed(self):
        with self.assertRaises(PackError):
            validate_pack({"id": "p", "version": "1.0.0", "min_core_version": "9.9.9", "workspace_type": "Document", "roles": ["a"], "rubric": "r"}, Path("/nonexistent"))

    def test_missing_required_fields_rejected(self):
        with self.assertRaises(PackError):
            validate_pack({"id": "p"}, Path("/nonexistent"))


class BuiltinPackTests(unittest.TestCase):
    def test_six_builtin_packs_validate_and_hash_freeze(self):
        hashes = {}
        for pack_dir in sorted(BUILTIN.iterdir()):
            doc = json.loads((pack_dir / "1.0.0" / "pack.yaml").read_text())
            validate_pack(doc, pack_dir / "1.0.0")
            hashes[pack_dir.name] = compute_pack_hash(pack_dir / "1.0.0")
            # typical + counter fixtures and templates exist
            self.assertTrue((pack_dir / "1.0.0" / "fixtures" / "typical").is_dir())
            self.assertTrue((pack_dir / "1.0.0" / "fixtures" / "counter").is_dir())
            self.assertTrue((pack_dir / "1.0.0" / "output-templates" / "report.md").is_file())
            self.assertTrue((pack_dir / "1.0.0" / "golden-cases").is_dir())
            self.assertTrue((pack_dir / "1.0.0" / "oracle").is_dir())
        self.assertEqual(len(hashes), 6)
        # frozen hash: re-computation is deterministic
        again = compute_pack_hash(BUILTIN / "doc-issue-identification" / "1.0.0")
        self.assertEqual(again, hashes["doc-issue-identification"])


class ImportSafetyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _payload(self, files):
        # JSON maps carry text; encode str values, pass bytes through.
        return json.dumps({name: (raw.decode() if isinstance(raw, bytes) else raw) for name, raw in files.items()}).encode()

    def test_zip_slip_and_executables_refused(self):
        with self.assertRaises(PackError):
            import_pack(self.root, pack_id="p", version="1.0.0", source_ref="s", authorization_ref="a", pack_bytes=self._payload({"../evil.md": b"x"}))
        with self.assertRaises(PackError):
            import_pack(self.root, pack_id="p", version="1.0.0", source_ref="s", authorization_ref="a", pack_bytes=self._payload({"script.sh": b"x"}))

    def test_fullmatch_rejects_traversal_ids(self):
        files = {
            "pack.yaml": json.dumps({"id": "p", "version": "1.0.0", "min_core_version": "1.5.0", "workspace_type": "Document", "roles": ["a"], "rubric": "r"}).encode(),
        }
        for bad_id in ("a/../../evil", "../p", "a:b"):
            with self.assertRaises(PackError):
                import_pack(self.root, pack_id=bad_id, version="1.0.0", source_ref="s", authorization_ref="a", pack_bytes=self._payload(files))

    def test_duplicate_version_is_immutable(self):
        files = {
            "pack.yaml": json.dumps({"id": "p-dup", "version": "1.0.0", "min_core_version": "1.5.0", "workspace_type": "Document", "roles": ["a"], "rubric": "r"}).encode(),
        }
        first = import_pack(self.root, pack_id="p-dup", version="1.0.0", source_ref="s", authorization_ref="a", pack_bytes=self._payload(files))
        with self.assertRaises(PackError):
            import_pack(self.root, pack_id="p-dup", version="1.0.0", source_ref="s", authorization_ref="a", pack_bytes=self._payload(files))
        self.assertEqual(first.name, "1.0.0")

    def test_malformed_pack_yaml_rejected_before_any_write(self):
        files = {
            "pack.yaml": '{"id": "p", "version": "1.0.0", "min_core_version": "1.5.0", "workspace_type": "Document", "roles": ["a"], "rubric": "r"}\n--extra',
            "task.md": "task",
        }
        with self.assertRaises(PackError):
            import_pack(self.root, pack_id="p-fail", version="1.0.0", source_ref="s", authorization_ref="a", pack_bytes=self._payload(files))
        self.assertFalse((self.root / "packs" / "p-fail").exists())

    def test_empty_rubric_rejected(self):
        with self.assertRaises(PackError):
            validate_pack({"id": "p", "version": "1.0.0", "min_core_version": "1.5.0", "workspace_type": "Document", "roles": ["a"], "rubric": "  "}, Path("/nonexistent"))

    def test_external_network_is_refused_even_with_authorization_ref(self):
        # S20: authorization_ref is an audit reference, NOT a grant. An
        # external pack may never expand network/shell scope.
        files = {
            "pack.yaml": json.dumps({"id": "p", "version": "1.0.0", "min_core_version": "1.5.0", "workspace_type": "Document", "roles": ["a"], "rubric": "r", "permissions": {"network": True, "shell": False}}).encode(),
            "task.md": b"task",
        }
        with self.assertRaises(PackError) as ctx:
            import_pack(self.root, pack_id="p", version="1.0.0", source_ref="s", authorization_ref="a", pack_bytes=self._payload(files))
        self.assertIn("not an authorization", str(ctx.exception))

    def test_external_import_without_permissions_succeeds(self):
        files = {
            "pack.yaml": json.dumps({"id": "p-ok", "version": "1.0.0", "min_core_version": "1.5.0", "workspace_type": "Document", "roles": ["a"], "rubric": "r"}).encode(),
            "task.md": b"task",
        }
        target = import_pack(self.root, pack_id="p-ok", version="1.0.0", source_ref="s", authorization_ref="a", pack_bytes=self._payload(files))
        self.assertTrue((target / "task.md").is_file())
        self.assertTrue((self.root / "packs" / "events.jsonl").is_file())


def _payload(*, pack_id: str = "p", version: str = "1.0.0", files: dict | None = None,
             **doc_extra) -> bytes:
    doc = {
        "id": pack_id, "version": version, "min_core_version": "1.5.0",
        "workspace_type": "Document", "roles": ["analyst"], "rubric": "r",
    }
    doc.update(doc_extra)
    entries = {"pack.yaml": json.dumps(doc), "task.md": "task"}
    entries.update(files or {})
    return json.dumps(entries).encode()


class PreviewConfirmTests(unittest.TestCase):
    """S20: preview is read-only and issues a bound one-time token; confirm is
    the only path that publishes."""

    NAME = "p-preview"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.session = "session-token-1"
        self.instance = "instance-1"

    def tearDown(self):
        self.tmp.cleanup()

    def _preview(self, payload=None, *, session=None, instance=None, now=None, name=None):
        return preview_pack(
            self.root, pack_bytes=payload or _payload(pack_id=self.NAME),
            source_ref="fixture", authorization_ref="audit-1",
            session_token=session or self.session, instance_id=instance or self.instance,
            now=now, pack_id=name or self.NAME,
        )

    def _confirm(self, preview, payload, *, session=None, instance=None, now=None,
                 key="idem-1"):
        return confirm_pack(
            self.root, confirm_token=preview["confirm_token"], pack_bytes=payload,
            idempotency_key=key, session_token=session or self.session,
            instance_id=instance or self.instance, now=now,
        )

    def test_preview_is_read_only_and_confirm_publishes_the_same_hash(self):
        payload = _payload(pack_id=self.NAME)
        preview = self._preview(payload)
        self.assertEqual(preview["mode"], "preview")
        self.assertEqual([row["path"] for row in preview["manifest"]], ["pack.yaml", "task.md"])
        self.assertEqual(len(preview["pack_hash"]), 64)
        # Preview wrote no pack and no registry event.
        self.assertFalse((self.root / "packs" / self.NAME).exists())
        self.assertFalse((self.root / "packs" / "events.jsonl").exists())

        result = self._confirm(preview, payload)
        self.assertEqual(result["mode"], "confirm")
        self.assertEqual(result["pack_hash"], preview["pack_hash"])
        target = self.root / "packs" / self.NAME / "1.0.0"
        self.assertEqual(compute_pack_hash(target), preview["pack_hash"])
        self.assertTrue(registration_state(self.root, target)["verified"])
        # The published content is exactly the previewed bytes.
        self.assertEqual((target / "task.md").read_text(), "task")

    def test_replay_of_the_token_is_refused(self):
        payload = _payload(pack_id=self.NAME)
        preview = self._preview(payload)
        self._confirm(preview, payload)
        with self.assertRaises(PackError) as ctx:
            self._confirm(preview, payload)
        self.assertIn("unknown, expired or already used", str(ctx.exception))

    def test_a_tampered_payload_is_refused(self):
        payload = _payload(pack_id=self.NAME)
        preview = self._preview(payload)
        tampered = _payload(pack_id=self.NAME, files={"task.md": "changed"})
        with self.assertRaises(PackError) as ctx:
            self._confirm(preview, tampered)
        self.assertIn("differs from the previewed payload", str(ctx.exception))
        self.assertFalse((self.root / "packs" / self.NAME).exists())

    def test_a_token_from_another_session_is_refused(self):
        payload = _payload(pack_id=self.NAME)
        preview = self._preview(payload)
        with self.assertRaises(PackError):
            self._confirm(preview, payload, session="other-session")

    def test_a_token_from_another_instance_is_refused(self):
        payload = _payload(pack_id=self.NAME)
        preview = self._preview(payload)
        with self.assertRaises(PackError):
            self._confirm(preview, payload, instance="other-instance")

    def test_an_expired_token_is_refused(self):
        payload = _payload(pack_id=self.NAME)
        preview = self._preview(payload, now=1000.0)
        with self.assertRaises(PackError) as ctx:
            self._confirm(preview, payload, now=1000.0 + CONFIRM_TTL_SECONDS + 1)
        self.assertIn("expired", str(ctx.exception))

    def test_confirm_requires_an_idempotency_key(self):
        payload = _payload(pack_id=self.NAME)
        preview = self._preview(payload)
        with self.assertRaises(PackError):
            self._confirm(preview, payload, key="")

    def test_preview_refuses_a_mismatched_requested_id(self):
        with self.assertRaises(PackError):
            self._preview(_payload(pack_id="other"), name=self.NAME)


class PathAndPayloadSafetyTests(unittest.TestCase):
    """S20/S21: payload paths, duplicates, extensions and sizes fail closed."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _preview(self, files):
        return preview_pack(
            self.root, pack_bytes=_payload(pack_id="p-safe", files=files),
            source_ref="fixture", authorization_ref="audit-1",
            session_token="s", instance_id="i", pack_id="p-safe",
        )

    def test_unsafe_paths_are_refused(self):
        for name in (
            "../evil.md", "a/../../b.md", "/absolute.md", "C:/drive.md",
            "C:stream.md", "\\\\server\\share.md", "nested\\windows.md",
            "nul.md", "CON.txt", "a//b.md", "a/./b.md", "trail. /x.md",
            "oracle/secret.md", "fixtures/Golden-Cases/x.md", "a\x00b.md",
            "a\x01b.md", "e\u0301.md",  # decomposed, not NFC
        ):
            with self.subTest(name=name), self.assertRaises(PackError):
                self._preview({name: "x"})

    def test_extension_allowlist_refuses_binaries_and_scripts(self):
        for name in ("template.xlsx", "template.pdf", "run.sh", "run.exe", "noext"):
            with self.subTest(name=name), self.assertRaises(PackError):
                self._preview({name: "x"})

    def test_case_insensitive_collisions_are_refused(self):
        with self.assertRaises(PackError) as ctx:
            self._preview({"A.md": "x", "a.md": "y"})
        self.assertIn("case-insensitive path collision", str(ctx.exception))

    def test_duplicate_json_keys_are_refused(self):
        raw = ('{"pack.yaml": %s, "task.md": "one", "task.md": "two"}'
               % json.dumps(json.dumps({
                   "id": "p-safe", "version": "1.0.0", "min_core_version": "1.5.0",
                   "workspace_type": "Document", "roles": ["a"], "rubric": "r",
               }))).encode()
        with self.assertRaises(PackError) as ctx:
            preview_pack(self.root, pack_bytes=raw, source_ref="s",
                         authorization_ref="a", session_token="s", instance_id="i")
        self.assertIn("duplicate key", str(ctx.exception))

    def test_file_and_total_size_caps_are_enforced(self):
        with self.assertRaises(PackError):
            self._preview({"big.md": "x" * (MAX_FILE_BYTES + 1)})
        with self.assertRaises(PackError):
            self._preview({"a.md": "x" * 200_000, "b.md": "x" * 200_000,
                           "c.md": "x" * 200_000})

    def test_too_many_files_are_refused(self):
        files = {f"f{index}.md": "x" for index in range(65)}
        with self.assertRaises(PackError):
            self._preview(files)

    def test_binary_values_are_refused(self):
        entries = json.loads(_payload(pack_id="p-safe"))
        entries["blob.md"] = {"not": "text"}
        with self.assertRaises(PackError):
            preview_pack(self.root, pack_bytes=json.dumps(entries).encode(),
                         source_ref="s", authorization_ref="a",
                         session_token="s", instance_id="i")


class SchemaStrictnessTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _preview(self, **doc_extra):
        return preview_pack(
            self.root, pack_bytes=_payload(pack_id="p-schema", **doc_extra),
            source_ref="s", authorization_ref="a", session_token="s",
            instance_id="i", pack_id="p-schema",
        )

    def test_unknown_pack_fields_are_refused(self):
        with self.assertRaises(PackError):
            self._preview(shell_command="rm -rf /")

    def test_unknown_permission_keys_are_refused(self):
        with self.assertRaises(PackError):
            self._preview(permissions={"filesystem": True})

    def test_limits_above_the_hard_cap_are_refused(self):
        with self.assertRaises(PackError):
            self._preview(limits={"max_files": 1000})

    def test_roles_must_be_simple_names(self):
        with self.assertRaises(PackError):
            self._preview(roles=["../admin"])

    def test_assertions_and_tags_must_be_string_lists(self):
        with self.assertRaises(PackError):
            self._preview(assertions=[{"text": "x"}])
        with self.assertRaises(PackError):
            self._preview(tags="not-a-list")


class AtomicPublicationTests(unittest.TestCase):
    """S21: a mid-import failure leaves no half-pack and no registry entry."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.payload = _payload(pack_id="p-atomic")

    def tearDown(self):
        self.tmp.cleanup()

    def _import(self, **kwargs):
        return import_pack(self.root, pack_id="p-atomic", version="1.0.0",
                           source_ref="s", authorization_ref="a",
                           pack_bytes=self.payload, **kwargs)

    def test_a_failed_write_leaves_no_pack_and_no_staging(self):
        real = loader._write_file_durable
        calls = {"n": 0}

        def flaky(path, raw):
            calls["n"] += 1
            if calls["n"] == 2:
                raise OSError("disk full")
            return real(path, raw)

        with mock.patch.object(loader, "_write_file_durable", side_effect=flaky):
            with self.assertRaises(OSError):
                self._import()
        self.assertFalse((self.root / "packs" / "p-atomic").exists())
        self.assertEqual(list((self.root / "packs").glob(".staging-*")), [])
        self.assertFalse((self.root / "packs" / "events.jsonl").exists())

    def test_a_failed_registration_rolls_the_pack_back(self):
        with mock.patch.object(loader, "_register_import", side_effect=RuntimeError("event stream stuck")):
            with self.assertRaises(PackError) as ctx:
                self._import()
        self.assertIn("rolled back", str(ctx.exception))
        self.assertFalse((self.root / "packs" / "p-atomic").exists())
        self.assertEqual(list((self.root / "packs").glob(".staging-*")), [])

    def test_a_hash_mismatch_is_refused(self):
        with self.assertRaises(PackError):
            self._import(expected_hash="0" * 64)
        self.assertFalse((self.root / "packs" / "p-atomic").exists())

    def test_a_case_insensitive_id_collision_is_refused(self):
        (self.root / "packs" / "P-ATOMIC").mkdir(parents=True)
        with self.assertRaises(PackError) as ctx:
            self._import()
        self.assertIn("case-insensitive pack id collision", str(ctx.exception))


class RegistryVerificationTests(unittest.TestCase):
    """S21: registered packs are hash-verified when read back."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.target = import_pack(
            self.root, pack_id="p-reg", version="1.0.0", source_ref="s",
            authorization_ref="a", pack_bytes=_payload(pack_id="p-reg"),
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_registered_pack_verifies(self):
        state = registration_state(self.root, self.target)
        self.assertEqual(state["registration"], "registered")
        self.assertTrue(state["verified"])
        self.assertEqual(state["registered_hash"], compute_pack_hash(self.target))

    def test_tampering_after_registration_is_detected(self):
        (self.target / "task.md").write_text("tampered")
        state = registration_state(self.root, self.target)
        self.assertFalse(state["verified"])
        self.assertIn("changed after registration", state["issue"])

    def test_an_unregistered_runtime_pack_is_not_claimed_verified(self):
        manual = self.root / "packs" / "p-manual" / "1.0.0"
        manual.mkdir(parents=True)
        (manual / "pack.yaml").write_text(json.dumps({
            "id": "p-manual", "version": "1.0.0", "min_core_version": "1.5.0",
            "workspace_type": "Document", "roles": ["a"], "rubric": "r",
        }))
        state = registration_state(self.root, manual)
        self.assertEqual(state["registration"], "unregistered")
        self.assertIsNone(state["verified"])

    def test_a_corrupt_registry_is_not_silently_ignored(self):
        with (self.root / "packs" / "events.jsonl").open("a", encoding="utf-8") as handle:
            handle.write("not-json\n")
        with self.assertRaises(PackError):
            registration_state(self.root, self.target)


if __name__ == "__main__":
    unittest.main()
