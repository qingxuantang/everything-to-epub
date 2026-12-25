import json, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import everything_to_epub as e2e


class CloudDeliveryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.library = self.root / "lib"
        e2e.main(["init", "--library", str(self.library)])
        self.paths = e2e.library_paths(str(self.library))
        (self.paths["epubs"] / "技术.epub").write_bytes(b"fake-epub")

    def tearDown(self):
        self.tmp.cleanup()

    def test_detect_finds_nutstore(self):
        (self.root / "Nutstore Files").mkdir()
        found = e2e.detect_cloud_dirs(home=self.root)
        self.assertEqual([f["name"] for f in found], ["坚果云"])

    def test_unconfigured_deliver_returns_none(self):
        self.assertIsNone(e2e.deliver_to_cloud(
            self.paths, [self.paths["epubs"] / "技术.epub"]))

    def test_set_cloud_and_deliver_copies_atomically(self):
        cloud = self.root / "Nutstore Files"
        cloud.mkdir()
        e2e.main(["set-cloud", str(cloud), "--name", "坚果云",
                  "--library", str(self.library)])
        report = e2e.deliver_to_cloud(
            self.paths, [self.paths["epubs"] / "技术.epub"])
        self.assertEqual(report["copied"], ["技术.epub"])
        self.assertTrue((cloud / "万物书架" / "技术.epub").exists())
        self.assertFalse(list((cloud / "万物书架").glob("*.tmp")))

    def test_missing_cloud_dir_fails_loudly(self):
        config = json.loads(self.paths["config"].read_text(encoding="utf-8"))
        config["delivery"] = {"cloud_dir": str(self.root / "gone" / "万物书架")}
        self.paths["config"].write_text(json.dumps(config), encoding="utf-8")
        with self.assertRaises(e2e.IntakeError):
            e2e.deliver_to_cloud(
                self.paths, [self.paths["epubs"] / "技术.epub"])

    def test_set_cloud_rejects_missing_path(self):
        code = e2e.main(["set-cloud", str(self.root / "nope"),
                         "--library", str(self.library)])
        self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
