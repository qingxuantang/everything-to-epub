import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CLI = Path(__file__).resolve().parent.parent / "scripts" / "everything_to_epub.py"


def run(*args):
    proc = subprocess.run(
        [sys.executable, str(CLI), "--json", *args],
        capture_output=True, text=True)
    return proc.returncode, json.loads(proc.stdout)


class CoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.library = self.root / "library"
        code, out = run("init", "--library", str(self.library))
        self.assertEqual(code, 0, out)
        self.assertTrue((self.library / "library.json").exists())

    def tearDown(self):
        self.tmp.cleanup()

    def write_md(self, name="note.md", body="# 测试文章\n\n正文内容。\n"):
        path = self.root / name
        path.write_text(body, encoding="utf-8")
        return path

    def test_add_md_and_dedup(self):
        src = self.write_md()
        code, out = run("add-md", str(src), "--library", str(self.library),
                        "--category", "技术")
        self.assertEqual(code, 0, out)
        self.assertFalse(out["duplicate"])
        self.assertEqual(out["title"], "测试文章")
        saved = Path(out["path"])
        self.assertTrue(saved.exists())
        self.assertIn("content_hash:", saved.read_text(encoding="utf-8"))

        code, out = run("add-md", str(src), "--library", str(self.library),
                        "--category", "技术")
        self.assertEqual(code, 0, out)
        self.assertTrue(out["duplicate"])

        code, out = run("list", "--library", str(self.library))
        self.assertEqual(code, 0, out)
        self.assertEqual(out["count"], 1)

    def test_missing_file_fails_loudly(self):
        code, out = run("add-md", str(self.root / "nope.md"),
                        "--library", str(self.library))
        self.assertEqual(code, 1)
        self.assertFalse(out["ok"])
        self.assertIn("not found", out["error"])

    def test_uninitialized_library_fails_loudly(self):
        src = self.write_md()
        code, out = run("add-md", str(src), "--library",
                        str(self.root / "never-init"))
        self.assertEqual(code, 1)
        self.assertIn("not initialized", out["error"])

    def test_local_image_localized(self):
        img = self.root / "pic.png"
        img.write_bytes(b"\x89PNG\r\n\x1a\nfake")
        src = self.write_md(body="# 带图文章\n\n![图](pic.png)\n")
        code, out = run("add-md", str(src), "--library", str(self.library))
        self.assertEqual(code, 0, out)
        self.assertEqual(out["images"]["copied"], ["pic.png"])
        saved = Path(out["path"]).read_text(encoding="utf-8")
        self.assertIn("assets/", saved)


if __name__ == "__main__":
    unittest.main()
