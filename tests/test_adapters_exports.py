import json
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

CLI = Path(__file__).resolve().parent.parent / "scripts" / "everything_to_epub.py"


def run(*args):
    proc = subprocess.run(
        [sys.executable, str(CLI), "--json", *args],
        capture_output=True, text=True)
    return proc.returncode, json.loads(proc.stdout)


def make_text_pdf(path, text="Hello Everything to EPUB. " * 10):
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n"
        + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, obj in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += (f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref}\n%%EOF").encode()
    path.write_bytes(bytes(out))


class AdaptersExportsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.library = self.root / "library"
        code, out = run("init", "--library", str(self.library))
        self.assertEqual(code, 0, out)

    def tearDown(self):
        self.tmp.cleanup()

    def test_pdf_intake(self):
        pdf = self.root / "book.pdf"
        make_text_pdf(pdf)
        code, out = run("add-pdf", str(pdf), "--library",
                        str(self.library), "--category", "技术")
        self.assertEqual(code, 0, out)
        self.assertEqual(out["pages"], 1)
        self.assertIn("Hello Everything", Path(out["path"]).read_text(
            encoding="utf-8"))

    def test_scanned_pdf_fails_loudly(self):
        pdf = self.root / "scan.pdf"
        make_text_pdf(pdf, text="")
        code, out = run("add-pdf", str(pdf), "--library", str(self.library))
        self.assertEqual(code, 1)
        self.assertIn("OCR", out["error"])

    def test_docx_intake(self):
        try:
            import docx
        except ImportError:
            self.skipTest("python-docx not installed")
        doc = docx.Document()
        doc.add_heading("文档标题", level=1)
        doc.add_paragraph("这是正文段落，内容足够长。" * 8)
        doc.add_paragraph("列表项一", style="List Bullet")
        path = self.root / "note.docx"
        doc.save(str(path))
        code, out = run("add-docx", str(path), "--library",
                        str(self.library), "--category", "技术")
        self.assertEqual(code, 0, out)
        saved = Path(out["path"]).read_text(encoding="utf-8")
        self.assertIn("source_type: docx", saved)
        self.assertIn("文档标题", saved)

    def seed_two(self):
        for name, title in [("a.md", "第一篇"), ("b.md", "第二篇")]:
            src = self.root / name
            src.write_text(f"# {title}\n\n正文内容，足够长。\n" * 5,
                           encoding="utf-8")
            code, out = run("add-md", str(src), "--library",
                            str(self.library), "--category", "技术")
            self.assertEqual(code, 0, out)

    def test_build_index(self):
        self.seed_two()
        code, out = run("build-index", "--library", str(self.library))
        self.assertEqual(code, 0, out)
        self.assertEqual(out["items"], 2)
        index = Path(out["index"]).read_text(encoding="utf-8")
        self.assertIn("第一篇", index)
        self.assertIn("搜索", index)

    def test_build_epub_incremental_and_nav(self):
        try:
            import ebooklib  # noqa: F401
        except ImportError:
            self.skipTest("EbookLib not installed")
        self.seed_two()
        code, out = run("build-epub", "--library", str(self.library))
        self.assertEqual(code, 0, out)
        self.assertEqual(len(out["built"]), 2)  # one EPUB per item
        epub_path = Path(out["built"][0]["path"])
        with zipfile.ZipFile(epub_path) as zf:
            names = zf.namelist()
        self.assertTrue(any(n.endswith("nav.xhtml") for n in names))
        self.assertTrue(any(n.endswith("toc.ncx") for n in names))
        code, out = run("build-epub", "--library", str(self.library))
        self.assertEqual(code, 0, out)
        self.assertEqual(out["built"], [])
        self.assertEqual(sorted(out["skipped_unchanged"]), ["第一篇", "第二篇"])


    def test_pdf_heading_detection_and_chapter_split(self):
        sys.path.insert(0, str(CLI.parent))
        import everything_to_epub as e2e
        text = ("intro line\n[ Section 1 ]\n"
                'lesson: "2.1 Claude API Basics"\nbody text here\n'
                "1.1 Claude API Basics & Making Requests\nmore body\n"
                "这是一个普通句子，后面还有很多内容继续写下去直到超过标题长度限制为止。\n")
        out = e2e.detect_pdf_headings(text)
        self.assertIn("## Section 1", out)
        self.assertIn("## 2.1 Claude API Basics", out)
        chapters = e2e.split_chapters("# T\n\nintro\n\n## A\n\na\n\n## B\n\nb")
        self.assertEqual([c[0] for c in chapters], [None, "A", "B"])


if __name__ == "__main__":
    unittest.main()
