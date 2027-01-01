"""Production Mac runtime packaging, without Xcode, Steam or device files."""
from pathlib import Path
import hashlib
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "Tools/MacLab"))
import package_files as files
import product


class MacProductTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.app = self.root / "Application.app"
        (self.app / "Frameworks").mkdir(parents=True)
        self.product = self.root / "product"
        self.product.mkdir()
        (self.product / files.ROOTS).write_bytes(b"fixture")
        for name, names in (("Frameworks", files.ADAPTERS | {files.ENGINE}),
                            ("MacRuntime", files.RESOURCES)):
            directory = self.product / name
            directory.mkdir(parents=True)
            for leaf in names:
                (directory / leaf).write_bytes(leaf.encode())

    def test_exact_runtime_and_attribution(self):
        staged = files.stage(self.product, self.app)
        self.assertIn(Path("CompatibilityRootCertificates.plist"), staged)
        self.assertIn(Path("MacRuntime/NOTICE.md"), staged)
        self.assertIn(Path("MacRuntime/ThirdParty.txt"), staged)
        self.assertIn(Path("Frameworks/libGLaDiOSMac.dylib"), staged)
        self.assertEqual(set(staged), {p.relative_to(self.product)
                                      for p in self.product.rglob("*") if p.is_file()})
        for f in staged:
            self.assertEqual((self.app / f).read_bytes(), (self.product / f).read_bytes())
        with self.assertRaises(ValueError):
            files.stage(self.product, self.app)

    def rejected(self):
        with self.assertRaises(ValueError):
            files.stage(self.product, self.app)
        self.assertFalse((self.app / "MacRuntime").exists())
        self.assertFalse((self.app / "Frameworks" / files.ENGINE).exists())

    def test_system_roots_must_be_a_regular_bundle_resource(self):
        root = self.product / files.ROOTS
        root.unlink()
        self.rejected()
        root.symlink_to(self.product / "MacRuntime/NOTICE.md")
        self.rejected()
        root.unlink()
        root.write_bytes(b"fixture")
        (self.app / files.ROOTS).write_bytes(b"existing")
        self.rejected()
        self.assertEqual((self.app / files.ROOTS).read_bytes(), b"existing")

    def test_managed_runtime_rejects_partial_or_linked_inputs(self):
        folder = self.product / "ManagedRuntime"
        folder.mkdir()
        (folder / "System.Private.CoreLib.dll").write_bytes(b"incomplete")
        self.rejected()
        self.assertFalse((self.app / "ManagedRuntime").exists())
        (folder / "System.Private.CoreLib.dll").unlink()
        folder.rmdir()
        folder.symlink_to(self.root)
        self.rejected()
        folder.unlink()
        runtime = self.product / "Frameworks/libcoreclr.dylib"
        runtime.write_bytes(b"not from the SDK")
        self.rejected()
        runtime.unlink()
        self.assertFalse((self.app / "Frameworks/libcoreclr.dylib").exists())

    def test_no_extra_files_or_omitted_adapters(self):
        for path in ("MacRuntime/Source.json", "Frameworks/game.dylib", "Session.log"):
            with self.subTest(path=path):
                f = self.product / path
                f.write_bytes(b"not a build input")
                self.rejected()
                f.unlink()
        adapter = self.product / "Frameworks/akAppKit.dylib"
        adapter.write_bytes(b"")
        self.rejected()
        adapter.unlink()
        self.rejected()

    def test_reject_symlinks_in_source_and_destination(self):
        path = self.product / "MacRuntime/opt-in.json"
        path.unlink()
        path.symlink_to("absent.json")
        self.rejected()
        path.unlink()
        path.write_text("[]")
        dest = self.app / "Frameworks/akAppKit.dylib"
        dest.symlink_to(self.root / "nowhere")
        self.rejected()
        self.assertTrue(dest.is_symlink())
        self.assertFalse((self.root / "nowhere").exists())

    def test_never_overwrite_an_existing_runtime(self):
        library = self.app / "Frameworks/akMetal.dylib"
        library.write_bytes(b"another component")
        self.rejected()
        self.assertEqual(library.read_bytes(), b"another component")

    def test_offline_only_accepts_pinned_archives(self):
        payload = b"synthetic source"
        name = "input.tar.gz"
        inputs = {name: ("https://example.invalid/input", hashlib.sha256(payload).hexdigest())}
        with patch.dict(product.prepare.SOURCES, inputs, clear=True), patch.object(
                product.prepare, "urlopen", side_effect=AssertionError("offline fetch")):
            with self.assertRaises(ValueError):
                product.resolve(self.root, True)
            target = self.root / name
            target.write_bytes(b"bad")
            with self.assertRaises(ValueError):
                product.resolve(self.root, True)
            target.write_bytes(payload)
            product.resolve(self.root, True)
            actual = self.root / "other"
            target.rename(actual)
            target.symlink_to(actual)
            with self.assertRaises(ValueError):
                product.resolve(self.root, True)

    def test_reject_a_bad_download_before_installation(self):
        from io import BytesIO
        name = "input.tar.gz"
        inputs = {name: ("https://example.invalid/input", "0" * 64)}
        with patch.dict(product.prepare.SOURCES, inputs, clear=True), patch.object(
                product.prepare, "urlopen", return_value=BytesIO(b"wrong input")):
            with self.assertRaises(ValueError):
                product.resolve(self.root, False)
            self.assertFalse((self.root / name).exists())
