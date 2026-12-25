"""Offline checks. Tests always sign with an ephemeral test key."""
from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from nacl.signing import SigningKey

import installer
import updates
from updates import Cancelled, EXE, SIGNATURE, Release, UpdateError


class Response(io.BytesIO):
    def __init__(self, data, status=200, length=None):
        super().__init__(data)
        self.status = status
        self.headers = {} if length is None else {"Content-Length": str(length)}


class Updates(unittest.TestCase):
    def setUp(self):
        self.private = SigningKey.generate()
        self.enterContext(patch.object(updates, "PUBLIC_KEY", self.private.verify_key))
        self.enterContext(patch.object(updates, "VERSION", "3.2.0"))
        self.directory = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.directory / EXE
        self.binary = b"MZ" + b"\x01" * 300000
        self.rel = Release("3.10.0", len(self.binary), hashlib.sha256(self.binary).hexdigest())
        self.sig = self.private.sign(self.rel.message()).signature
        self.meta = dict(
            draft=False, prerelease=False, tag_name="v3.10.0",
            assets=[
                dict(name=EXE, state="uploaded", size=self.rel.size,
                     browser_download_url=self.rel.url, digest="sha256:" + self.rel.digest),
                dict(name=SIGNATURE, state="uploaded", size=64, browser_download_url=self.rel.url + ".sig")
            ]
        )

    def test_numeric_versions(self):
        self.assertEqual(updates.parse_latest(self.meta, "3.9.8"), self.rel)
        for version in ("3.10.0", "3.10.1", "4.0.0"):
            self.assertIsNone(updates.parse_latest(self.meta, version))
        for version in ("1.9", "3.2.1-rc", "03.2.1", "2.1.2/other", "1.0.65536", None):
            with self.subTest(version=version), self.assertRaises(UpdateError):
                updates.version_tuple(version)

    def test_ignore_nonfinal_releases(self):
        for key in ("draft", "prerelease"):
            self.meta[key] = True
            self.assertIsNone(updates.parse_latest(self.meta, "1.0.0"))
            self.meta[key] = False
        with patch.object(updates, "fetch", return_value=Response(json.dumps(self.meta).encode())) as get:
            self.assertIsNone(updates.check("3.10.0"))
            get.assert_called_once()

    def test_strict_release_assets(self):
        exe, sig = self.meta["assets"]
        for assets in (
            [], [exe], [exe, sig, sig], [dict(exe, state="new"), sig],
            [dict(exe, size=True), sig], [dict(exe, size=updates.MAX_BYTES+1), sig],
            [dict(exe, digest=None), sig], [dict(exe, digest="sha256:x"), sig],
            [exe, dict(sig, size=65)], [exe, dict(sig, browser_download_url="https://github.com/elsewhere")]
        ):
            with self.subTest(assets=assets), self.assertRaises(UpdateError):
                updates.parse_latest(dict(self.meta, assets=assets), "1.0.0")

    def test_allowlisted_https_only(self):
        updates.require_https(self.rel.url)
        updates.require_https("https://release-assets.githubusercontent.com/release")
        for link in ("http://github.com/x", "file:///x", "https://api.github.com.example.org",
                     "https://api.github.com@unknown.invalid/releases", "https://github.com:9999"):
            with self.subTest(url=link), self.assertRaises(UpdateError):
                updates.GitHubRedirect().redirect_request(None, None, 302, "", {}, link)

    def test_check_reads_only_metadata_and_signature(self):
        with patch.object(updates, "fetch", side_effect=[
            Response(json.dumps(self.meta).encode()), Response(self.sig)
        ]) as get:
            self.assertEqual(updates.check("3.2.0"), (self.rel, self.sig))
            self.assertEqual([c.args[0] for c in get.call_args_list], [updates.LATEST, self.rel.url + ".sig"])

    def test_invalid_or_missing_signature(self):
        for sig in (self.sig[:-1], self.sig + b"x", SigningKey.generate().sign(self.rel.message()).signature):
            with self.subTest(length=len(sig)), self.assertRaises(UpdateError), patch.object(
                    updates, "fetch", side_effect=[Response(json.dumps(self.meta).encode()), Response(sig)]):
                updates.check("3.2.0")
        for changed in (Release("3.10.1", self.rel.size, self.rel.digest),
                        Release(self.rel.version, self.rel.size + 1, self.rel.digest),
                        Release(self.rel.version, self.rel.size, "a"*64)):
            with self.assertRaises(UpdateError):
                changed.verify(self.sig)

    def test_api_unavailable(self):
        for code in (403, 404, 429):
            with self.assertRaises(UpdateError), patch.object(
                    updates, "fetch", side_effect=HTTPError(updates.LATEST, code, "Unavailable", {}, None)):
                updates.check("3.2.0")
        with self.assertRaises(UpdateError), patch.object(updates, "fetch",
                                                          return_value=Response(b"x"*(updates.MAX_JSON+1))):
            updates.check("3.2.0")

    def test_download_integrity_and_no_overwrite(self):
        progress = []
        with patch.object(updates, "fetch", return_value=Response(self.binary, length=len(self.binary))):
            updates.download(self.rel, self.sig, self.path, Event(), progress.append)
        self.assertEqual(progress[-1], 100)
        self.assertEqual(self.path.read_bytes(), self.binary)
        self.rel.verify_file(self.path)
        with self.assertRaises(FileExistsError):
            updates.download(self.rel, self.sig, self.path, Event(), progress.append)

    def test_download_cannot_downgrade(self):
        with patch.object(updates, "VERSION", "4.0.0"), patch.object(updates, "fetch") as get:
            with self.assertRaises(UpdateError):
                updates.download(self.rel, self.sig, self.path, Event(), Mock())
            get.assert_not_called()
            self.assertFalse(self.path.exists())

    def test_bad_payload_does_not_start(self):
        for i, response in enumerate([Response(self.binary, status=206), Response(self.binary, length=42),
                                      Response(b"X"+self.binary[1:]), Response(self.binary[1:]),
                                      Response(self.binary+b"x")]):
            with self.subTest(i=i), patch.object(updates, "fetch", return_value=response), self.assertRaises(UpdateError):
                updates.download(self.rel, self.sig, self.directory/str(i), Event(), Mock())

    def test_cancelled_update_preserves_renamed_exe(self):
        target = self.directory/"星原尋蛋.exe"
        target.write_bytes(b"old")
        cancel = Event()
        with patch.object(sys, "frozen", True, create=True), patch.object(installer, "executable", return_value=target), \
             patch.object(installer, "launch") as start, patch.object(updates, "fetch", return_value=Response(self.binary)):
            with self.assertRaises(Cancelled):
                installer.prepare(self.rel, self.sig, cancel, lambda pct: cancel.set())
            start.assert_not_called()
        self.assertEqual(target.read_bytes(), b"old")
        self.assertEqual(list(self.directory.iterdir()), [target])

    def test_stage_cannot_target_other_directory(self):
        for token in ("", "../", "f"*31, "g"*32):
            with self.assertRaises(UpdateError):
                installer.stage_for(self.path, token)
        folder = installer.stage_for(self.path, "a"*32)
        folder.mkdir()
        request = dict(target="../elsewhere.exe", version="3.2.0",
                       release=vars(self.rel), signature=self.sig.hex())
        (folder/"request.json").write_text(json.dumps(request), encoding="utf8")
        with self.assertRaises(UpdateError):
            installer.load_request(folder)
        extra = folder/"unrelated"
        extra.write_bytes(b"keep")
        self.assertFalse(installer.remove_stage(folder))
        self.assertEqual(extra.read_bytes(), b"keep")
        self.assertFalse(installer.remove_stage(self.directory))

    def test_win32_file_lock_retry(self):
        with patch.object(installer.os, "replace", side_effect=[PermissionError(), None]) as replace, \
             patch.object(installer.time, "sleep"):
            installer.replace_when_unlocked(self.directory/"new", self.path)
            self.assertEqual(replace.call_count, 2)

    def test_new_interpreter_for_restart(self):
        with patch.object(installer.subprocess, "Popen") as popen:
            installer.launch(self.path, "--self-test", self.rel.version)
        args, kwargs = popen.call_args
        self.assertEqual(args[0], [str(self.path), "--self-test", self.rel.version])
        self.assertEqual(kwargs["env"]["PYINSTALLER_RESET_ENVIRONMENT"], "1")
        self.assertFalse(kwargs.get("shell", False))


if __name__ == "__main__":
    unittest.main()
