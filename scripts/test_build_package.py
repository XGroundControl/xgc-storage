"""Verify public Go module identity and reject mutable or incomplete inputs."""
from pathlib import Path
import runpy
import unittest


validate = runpy.run_path(str(Path(__file__).with_name("build-package.py")))["validate_xrpc"]


class PublicXRPC(unittest.TestCase):
    def setUp(self):
        path = "github.com/XGroundControl/xgc-xrpc/go"
        version = "v0.0.0-20260101000000-" + "a" * 12
        checksum = "h1:" + "A" * 43 + "="
        self.module = dict(Path=path, Version=version, Sum=checksum, GoModSum=checksum)
        self.sums = f"{path} {version} {checksum}\n{path} {version}/go.mod {checksum}\n"

    def test_pinned_source(self):
        self.assertEqual(validate(self.module, self.sums), self.module)

    def test_reject_local_or_unpinned(self):
        for change in (dict(Path="../other"), dict(Path="example.org/other"), dict(Version="main"),
                       dict(Replace={"Path": "./mutable"}), dict(Replace=self.module), dict(Main=True), dict(Sum=""), dict(GoModSum="")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate({**self.module, **change}, self.sums)

    def test_require_both_checksum_records(self):
        for line in self.sums.splitlines():
            with self.assertRaises(ValueError):
                validate(self.module, line)


if __name__ == "__main__":
    unittest.main()
