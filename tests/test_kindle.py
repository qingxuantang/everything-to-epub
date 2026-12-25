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


class KindleTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.library = self.root / "library"
        code, out = run("init", "--library", str(self.library))
        self.assertEqual(code, 0, out)
        src = self.root / "a.md"
        src.write_text("# 第一篇\n\n正文内容，足够长。\n" * 5, encoding="utf-8")
        code, out = run("add-md", str(src), "--library", str(self.library),
                        "--category", "技术")
        self.assertEqual(code, 0, out)

    def tearDown(self):
        self.tmp.cleanup()

    def configure(self):
        config_path = self.library / "library.json"
        config = json.loads(config_path.read_text(encoding="utf-8"))
        config["kindle"] = {
            "enabled": True, "address": "me@kindle.com",
            "smtp": {"host": "smtp.example.com", "port": 465,
                     "user": "me@example.com",
                     "password_env": "E2E_SMTP_PASSWORD",
                     "use_ssl": True}}
        config_path.write_text(json.dumps(config, ensure_ascii=False),
                               encoding="utf-8")

    def test_unconfigured_fails_loudly(self):
        code, out = run("send-kindle", "--library", str(self.library))
        self.assertEqual(code, 1)
        self.assertIn("not configured", out["error"])

    def test_dry_run(self):
        try:
            import ebooklib  # noqa: F401
        except ImportError:
            self.skipTest("EbookLib not installed")
        self.configure()
        code, out = run("send-kindle", "--library", str(self.library),
                        "--dry-run")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out["sent"]), 1)
        self.assertTrue(out["sent"][0]["dry_run"])
        self.assertEqual(out["sent"][0]["to"], "me@kindle.com")

    def test_missing_password_env_fails_loudly(self):
        try:
            import ebooklib  # noqa: F401
        except ImportError:
            self.skipTest("EbookLib not installed")
        self.configure()
        code, out = run("send-kindle", "--library", str(self.library))
        self.assertEqual(code, 1)
        self.assertIn("E2E_SMTP_PASSWORD", out["error"])


if __name__ == "__main__":
    unittest.main()
