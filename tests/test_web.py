import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CLI = Path(__file__).resolve().parent.parent / "scripts" / "everything_to_epub.py"

ARTICLE_HTML = """<!DOCTYPE html><html><head><title>示例文章 - 站点名</title>
<meta property="og:title" content="示例文章">
<meta name="author" content="张三"></head><body>
<nav>导航链接一 导航链接二</nav>
<article><h1>示例文章</h1>
<p>这是第一段正文，内容足够长，用来通过正文提取的最小长度检查，继续补充一些文字让它更像真实文章的段落。</p>
<p>第二段包含<strong>加粗</strong>和<a href="https://example.com/ref">链接</a>，同样补充足够多的文字内容来模拟真实段落长度。</p>
<h2>小节标题</h2>
<p>第三段在小节下面，继续写满一整段，确保提取结果包含标题层级和正文，并且总长度超过阈值。</p>
</article><footer>页脚版权信息</footer></body></html>"""

THIN_HTML = "<html><head><title>空页</title></head><body><p>太短了</p></body></html>"


def run(*args):
    proc = subprocess.run(
        [sys.executable, str(CLI), "--json", *args],
        capture_output=True, text=True)
    return proc.returncode, json.loads(proc.stdout)


class WebTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.library = self.root / "library"
        code, out = run("init", "--library", str(self.library))
        self.assertEqual(code, 0, out)

    def tearDown(self):
        self.tmp.cleanup()

    def add_html(self, html, name="page.html", extractor="bs4"):
        path = self.root / name
        path.write_text(html, encoding="utf-8")
        return run("add-url", "https://example.com/article",
                   "--library", str(self.library),
                   "--html-file", str(path),
                   "--extractor", extractor,
                   "--category", "技术")

    def test_bs4_extraction_and_metadata(self):
        code, out = self.add_html(ARTICLE_HTML)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["extractor"], "bs4")
        self.assertEqual(out["title"], "示例文章")
        saved = Path(out["path"]).read_text(encoding="utf-8")
        self.assertIn("source_type: web", saved)
        self.assertIn("author: 张三", saved)
        self.assertIn("## 小节标题", saved)
        self.assertIn("原文链接：https://example.com/article", saved)
        self.assertNotIn("导航链接一", saved)
        self.assertNotIn("页脚版权", saved)

    def test_duplicate_url_content(self):
        code, out = self.add_html(ARTICLE_HTML)
        self.assertEqual(code, 0, out)
        code, out = self.add_html(ARTICLE_HTML)
        self.assertEqual(code, 0, out)
        self.assertTrue(out["duplicate"])

    def test_thin_page_fails_loudly(self):
        code, out = self.add_html(THIN_HTML)
        self.assertEqual(code, 1)
        self.assertFalse(out["ok"])
        self.assertIn("could not extract", out["error"])


if __name__ == "__main__":
    unittest.main()
