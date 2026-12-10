import base64
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from ops import checkpoint_envelope as checkpoint


RUN = {
    "COREFETCH_CHECKPOINT_KEY": base64.b64encode(b"1" * 32).decode(),
    "GITHUB_REPOSITORY": "example/CoreFetch-Bot",
    "GITHUB_RUN_ID": "142",
    "GITHUB_RUN_ATTEMPT": "2",
}


class CheckpointEnvelopeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.stage = self.root / "stage"
        self.stage.mkdir()
        self.artifact = self.root / "checkpoint.bin"
        self.dest = self.root / "restore"
        self.files = {
            "base-rev": b"c" * 40 + b"\n",
            "plan.json": b"{\"tasks\":[1]}\n",
            "state.json": b"{\"note\":\"private fixture text\"}\n",
            **{name: b"fixture-" + name.encode() for name in checkpoint.ALLOWLIST - checkpoint.REQUIRED},
        }
        for name, content in self.files.items():
            (self.stage / name).write_bytes(content)

    def seal(self):
        checkpoint.seal(self.stage, self.artifact, RUN)

    def open(self, config=RUN, dest=None):
        checkpoint.open_envelope(self.artifact, dest or self.dest, config)

    def test_round_trip_byte_exact_and_private_modes(self):
        self.seal()
        ciphertext = self.artifact.read_bytes()
        self.assertTrue(ciphertext.startswith(checkpoint.MAGIC))
        self.assertNotIn(b"private fixture text", ciphertext)
        self.assertEqual(stat.S_IMODE(self.artifact.stat().st_mode), 0o600)
        self.dest.mkdir()
        self.open()
        self.assertEqual({p.name: p.read_bytes() for p in self.dest.iterdir()}, self.files)
        self.assertEqual(stat.S_IMODE(self.dest.stat().st_mode), 0o700)
        self.assertTrue(all(stat.S_IMODE(p.stat().st_mode) == 0o600 for p in self.dest.iterdir()))
        self.assertEqual(list(self.root.glob(".cf-*")), [])

    def test_cli_round_trip(self):
        tool = Path(checkpoint.__file__)
        env = {**os.environ, **RUN}
        self.assertEqual(subprocess.run([sys.executable, str(tool), "seal", str(self.stage), str(self.artifact)],
                                        env=env, capture_output=True).returncode, 0)
        self.assertEqual(subprocess.run([sys.executable, str(tool), "open", str(self.artifact), str(self.dest)],
                                        env=env, capture_output=True).returncode, 0)
        self.assertEqual((self.dest / "state.json").read_bytes(), self.files["state.json"])

    def test_each_encryption_uses_a_fresh_nonce(self):
        self.seal()
        other = self.root / "second.bin"
        checkpoint.seal(self.stage, other, RUN)
        nonce_start = len(checkpoint.MAGIC)
        nonce_end = nonce_start + checkpoint.NONCE_BYTES
        self.assertNotEqual(self.artifact.read_bytes()[nonce_start:nonce_end], other.read_bytes()[nonce_start:nonce_end])

    def test_wrong_repository_run_attempt_or_key_writes_no_plaintext(self):
        self.seal()
        for key, value in [
            ("GITHUB_REPOSITORY", "another/CoreFetch-Bot"),
            ("GITHUB_RUN_ID", "143"),
            ("GITHUB_RUN_ATTEMPT", "3"),
            ("COREFETCH_CHECKPOINT_KEY", base64.b64encode(b"2" * 32).decode()),
        ]:
            with self.subTest(key=key):
                with self.assertRaisesRegex(checkpoint.EnvelopeError, "authentication"):
                    self.open({**RUN, key: value})
                self.assertFalse(self.dest.exists())

    def test_corruption_or_truncated_envelope_writes_no_plaintext(self):
        self.seal()
        good = self.artifact.read_bytes()
        for bad in [good[:-1], good[:-1] + bytes([good[-1] ^ 1]), b"bad" + good[3:]]:
            with self.subTest(size=len(bad)):
                self.artifact.write_bytes(bad)
                with self.assertRaises(checkpoint.EnvelopeError):
                    self.open()
                self.assertFalse(self.dest.exists())

    def test_all_required_files_and_valid_base_revision_mandatory(self):
        for name in checkpoint.REQUIRED:
            with self.subTest(name=name):
                (self.stage / name).unlink()
                with self.assertRaisesRegex(checkpoint.EnvelopeError, "required"):
                    self.seal()
                self.assertFalse(self.artifact.exists())
                (self.stage / name).write_bytes(self.files[name])
        (self.stage / "base-rev").write_bytes(b"abbrev")
        with self.assertRaisesRegex(checkpoint.EnvelopeError, "hexadecimal"):
            self.seal()

    def test_unknown_stage_file_and_file_or_aggregate_size_fail_closed(self):
        extra = self.stage / "unknown.json"
        extra.write_bytes(b"unapproved")
        with self.assertRaisesRegex(checkpoint.EnvelopeError, "unapproved"):
            self.seal()
        extra.unlink()
        with self.assertRaisesRegex(checkpoint.EnvelopeError, "size"), patch.object(checkpoint, "MAX_FILE_BYTES", 16):
            self.seal()
        with self.assertRaisesRegex(checkpoint.EnvelopeError, "size"), patch.object(checkpoint, "MAX_PLAINTEXT_BYTES", 100):
            self.seal()
        self.assertFalse(self.artifact.exists())

    def test_stage_member_and_intermediate_symlinks_are_rejected(self):
        external = self.root / "outside"
        external.write_bytes(self.files["state.json"])
        member = self.stage / "state.json"
        member.unlink()
        member.symlink_to(external)
        with self.assertRaises(OSError):
            self.seal()
        member.unlink()
        member.write_bytes(self.files["state.json"])
        alias = self.root / "symlink"
        alias.symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(OSError):
            checkpoint.seal(alias / "stage", self.artifact, RUN)
        with self.assertRaisesRegex(checkpoint.EnvelopeError, "traversal"):
            checkpoint.seal(self.stage / ".." / "stage", self.artifact, RUN)
        self.assertFalse(self.artifact.exists())

    def test_authenticated_manifest_rejects_unapproved_names_and_trailing_bytes(self):
        key, aad = checkpoint.identity(RUN)
        known = [(b"base-rev", b"a" * 40), (b"plan.json", b"{}"), (b"state.json", b"{}")]
        for members, trailing in [
            (known + [(b"nested/second", b"x")], b""),
            (known + [(b"state.json", b"{}")], b""),
            (known, b"trailing"),
        ]:
            with self.subTest(members=members, trailing=trailing):
                payload = checkpoint._U16.pack(len(members)) + b"".join(
                    checkpoint._RECORD.pack(len(name), len(data)) + name + data for name, data in members
                ) + trailing
                nonce = os.urandom(checkpoint.NONCE_BYTES)
                sealed = AESGCM(key).encrypt(nonce, payload, aad)
                self.artifact.write_bytes(checkpoint.MAGIC + nonce + sealed)
                with self.assertRaises(checkpoint.EnvelopeError):
                    self.open()
                self.assertFalse(self.dest.exists())

    def test_rejects_existing_outputs_without_overwriting_them(self):
        self.artifact.write_bytes(b"existing")
        with self.assertRaises(FileExistsError):
            self.seal()
        self.assertEqual(self.artifact.read_bytes(), b"existing")
        self.artifact.unlink()
        self.seal()
        self.dest.mkdir()
        marker = self.dest / "existing"
        marker.write_bytes(b"keep this")
        with self.assertRaises(OSError):
            self.open()
        self.assertEqual([p.name for p in self.dest.iterdir()], ["existing"])
        self.assertEqual(marker.read_bytes(), b"keep this")
        self.assertEqual(list(self.root.glob(".cf-*")), [])

    def test_secret_and_run_environment_are_required(self):
        for bad in ["", base64.b64encode(b"short").decode(), "!" * 44]:
            with self.subTest(bad=bad):
                with self.assertRaisesRegex(checkpoint.EnvelopeError, "key"):
                    checkpoint.identity({**RUN, "COREFETCH_CHECKPOINT_KEY": bad})
        for key in ("GITHUB_REPOSITORY", "GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT"):
            with self.subTest(key=key):
                with self.assertRaisesRegex(checkpoint.EnvelopeError, "required"):
                    checkpoint.identity({**RUN, key: ""})


if __name__ == "__main__":
    unittest.main()
