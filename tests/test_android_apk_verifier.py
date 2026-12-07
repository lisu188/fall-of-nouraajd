import importlib.util
import json
import tempfile
import unittest
import warnings
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("verify_apk", ROOT / "android/verify-apk.py")
VERIFIER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(VERIFIER)


class AndroidApkVerifierTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.apk = Path(temporary.name) / "fixture.apk"
        self.prefix = "lib/arm64-v8a/"
        self.entries = [(self.prefix + name, {"soname": name, "needed": ["libc.so"]})
                        for name in sorted(VERIFIER.REQUIRED | {"libpython3.14.so"})]

    def verify(self):
        with warnings.catch_warnings(), zipfile.ZipFile(self.apk, "w") as archive:
            warnings.simplefilter("ignore", UserWarning)
            for name, metadata in self.entries:
                archive.writestr(name, json.dumps(metadata))

        def inspect(_, path):
            metadata = json.loads(path.read_text())
            if metadata.get("wrong_architecture"):
                raise ValueError("expected an AArch64 ELF64 shared object")
            return set(metadata["needed"]), metadata.get("soname")

        with patch.object(VERIFIER, "inspect_elf", side_effect=inspect):
            VERIFIER.verify_apk(self.apk, "unused", {"libc.so"})

    def test_complete_native_payload(self):
        self.entries.append(("assets/python/lib/python3.14/lib-dynload/_ssl.so",
                             {"needed": ["libpython3.14.so", "libc.so"]}))
        self.verify()

    def test_missing_transitive_dependency(self):
        self.entries[0][1]["needed"].append("libmissing.so")
        with self.assertRaisesRegex(ValueError, "missing DT_NEEDED libmissing.so"):
            self.verify()

    def test_duplicate_entry(self):
        self.entries.append(self.entries[0])
        with self.assertRaisesRegex(ValueError, "duplicate APK entry"):
            self.verify()

    def test_wrong_abi(self):
        self.entries.append(("lib/x86_64/libwrong.so", {"needed": []}))
        with self.assertRaisesRegex(ValueError, "unexpected JNI path"):
            self.verify()

    def test_wrong_elf_architecture(self):
        self.entries[0][1]["wrong_architecture"] = True
        with self.assertRaisesRegex(ValueError, "expected an AArch64 ELF64 shared object"):
            self.verify()

    def test_missing_interpreter(self):
        self.entries = [entry for entry in self.entries if "libpython" not in entry[0]]
        with self.assertRaisesRegex(ValueError, "exactly one CPython interpreter"):
            self.verify()

    def test_multiple_interpreters(self):
        self.entries.append((self.prefix + "libpython3.15.so", {"needed": []}))
        with self.assertRaisesRegex(ValueError, "exactly one CPython interpreter"):
            self.verify()

    def test_missing_main(self):
        self.entries = [entry for entry in self.entries if not entry[0].endswith("libmain.so")]
        with self.assertRaisesRegex(ValueError, "missing JNI library: libmain.so"):
            self.verify()

    def test_duplicate_soname(self):
        self.entries.append((self.prefix + "libalias.so", dict(self.entries[0][1])))
        with self.assertRaisesRegex(ValueError, "duplicate SONAME"):
            self.verify()

    def test_legacy_sdl(self):
        self.entries.append((self.prefix + "libSDL2.so", {"needed": []}))
        with self.assertRaisesRegex(ValueError, "legacy SDL2 library"):
            self.verify()


if __name__ == "__main__":
    unittest.main()
