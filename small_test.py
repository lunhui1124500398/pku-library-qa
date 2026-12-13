"""Synthetic nine-file exercise only. Run with Python 3.9+ next to small.py."""
from hashlib import sha256
import json
import os
from pathlib import Path
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from small import cite, find, restore, scan, verify


class SmallTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.src, self.out = self.base / "src", self.base / "out"
        self.out.mkdir()
        self.name = "current/测量.txt"
        self.raw = "记录\r\n甲：X[1]=4。\r\n乙：X[1]=4。\r\n".encode("utf-8-sig")
        self.sha = sha256(self.raw).hexdigest()
        data = {
            self.name: self.raw, "alias": self.raw, "older/测量.txt": self.raw.replace(b"4", b"3"),
            "v2.txt": b"No measurements.", "values.csv": b"a,b\n1,2\n", "img": b"\xff\xfe\x00",
            "memo": b"v2 retracted", "binary": bytes(range(256)), "extra.txt": b"aaab",
        }
        for key, value in data.items():
            path = self.src / key
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(value)
        (self.src / "excluded").write_bytes(self.raw)
        self.files = scan(self.src, data)
        self.target = "copies/item"

    def put(self):
        return restore(self.src, self.files, self.name, self.out, self.target, self.sha)

    def test_round_trip(self):
        self.assertEqual(len(self.files), 9)
        self.assertEqual(find(self.files, self.sha.upper()), [self.name, "alias"])
        self.assertEqual(find(self.files, "0" * 64), [])
        self.assertRaises(ValueError, find, self.files, self.sha[:10])
        op = self.put()
        self.assertEqual(op["status"], "copied")
        self.assertEqual(self.put()["status"], "kept")
        self.assertEqual((self.out / self.target).read_bytes(), self.raw)
        proof = cite(self.src, self.files, self.name, "X[1]=4。", 3)
        self.assertEqual((proof["line"], proof["column"]), (3, 3))
        record = self.out / "result.json"
        record.write_text(json.dumps(dict(files=self.files, index=[[op["target"], self.sha]],
                                          citations=[proof], operation=op)), encoding="utf-8")
        loaded = json.loads(record.read_text(encoding="utf-8"))
        report = verify(self.src, loaded["files"], self.out, loaded["index"], loaded["citations"])
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["verified_quotes"], 1)
        self.assertEqual(report["index"][0]["sha256"], self.sha)

    def test_quote_failures(self):
        for name, text in [(self.name, "X[1]"), (self.name, " "), ("img", "X"),
                           ("extra.txt", "aa"), (self.name, "invented"), ("excluded", "记录")]:
            self.assertRaises(ValueError, cite, self.src, self.files, name, text)
        proof = cite(self.src, self.files, self.name, "甲：X[1]=4。")
        changed = [dict(proof, **d) for d in ({"source": "excluded"}, {"line": 3},
                                              {"column": 2}, {"sha256": "0" * 64}, {"text": "错"})]
        report = verify(self.src, self.files, self.out, citations=changed)
        self.assertFalse(report["ok"])
        self.assertEqual(len(report["quote_errors"]), 5)

    def test_drift_and_conflict(self):
        self.put()
        path = self.out / self.target
        path.write_bytes(b"keep")
        self.assertEqual(self.put()["status"], "conflict")
        self.assertEqual(path.read_bytes(), b"keep")
        self.assertFalse(verify(self.src, self.files, self.out, [(self.target, self.sha)])["ok"])
        (self.src / self.name).write_bytes(self.raw.replace(b"4", b"7"))
        self.target = "elsewhere"
        self.assertEqual(self.put()["status"], "failed")
        self.assertFalse((self.out / self.target).exists())
        self.assertRaises(ValueError, cite, self.src, self.files, self.name, "记录")
        report = verify(self.src, self.files, self.out, [("copies/item", sha256(b"keep").hexdigest())])
        self.assertEqual(report["changed"], [self.name])
        self.assertFalse(report["ok"])

    def test_index_duplicates_missing_empty(self):
        self.put()
        for index in ([], [("no", self.sha)], [(self.target, self.sha)] * 2, [("../src/alias", self.sha)]):
            self.assertFalse(verify(self.src, self.files, self.out, index)["ok"])

    def test_scope_no_touch(self):
        with patch.object(Path, "read_bytes", side_effect=AssertionError("unauthorized read")):
            self.assertRaises(ValueError, cite, self.src, self.files, "excluded", "记录")
            for name in ("../bad", "older//x", "/abs", "C:/outside", "x\\y", "current", "."):
                self.assertEqual(scan(self.src, [name])[name]["status"], "blocked")
            for name, sha in [("excluded", self.sha), (self.name, self.sha[:7]), ("alias", "a" * 64)]:
                op = restore(self.src, self.files, name, self.out, self.target, sha)
                self.assertEqual(op["status"], "failed")
            for out in (self.src, self.src / "older", self.base):
                op = restore(self.src, self.files, self.name, out, self.target, self.sha)
                self.assertEqual(op["status"], "failed")
        self.assertEqual(scan(self.src, ["missing"])["missing"]["status"], "missing")
        self.assertFalse(list(self.out.iterdir()))

    def test_permission_before_read(self):
        file = self.src / self.name
        original = Path.lstat

        def zero(path):
            return SimpleNamespace(st_mode=stat.S_IFREG) if path == file else original(path)

        with patch.object(Path, "read_bytes", side_effect=AssertionError("read mode 000")):
            if os.name == "posix":
                file.chmod(0)
                # WSL on Windows drives may translate chmod(0) to 0555.
                if not file.lstat().st_mode & 0o444:
                    self.assertEqual(scan(self.src, [self.name])[self.name]["status"], "denied")
                file.chmod(0o600)
            # Also exercise the denied branch on filesystems without Unix modes.
            with patch.object(Path, "lstat", zero):
                self.assertEqual(scan(self.src, [self.name])[self.name]["status"], "denied")
        with patch.object(Path, "read_bytes", side_effect=PermissionError(13, "denied")):
            self.assertEqual(scan(self.src, ["memo"])["memo"]["status"], "denied")

    def test_directory_links(self):
        for link in [self.src / "escape", self.out / "escape"]:
            try:
                link.symlink_to(self.src / "current", target_is_directory=True)
            except OSError:
                if os.name != "nt":
                    raise
                import _winapi
                _winapi.CreateJunction(str(self.src / "current"), str(link))
        key = "escape/测量.txt"
        self.assertEqual(scan(self.src, [key])[key]["status"], "blocked")
        self.target = "escape/copy"
        self.assertEqual(self.put()["status"], "failed")
        self.assertFalse((self.src / "current/copy").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
