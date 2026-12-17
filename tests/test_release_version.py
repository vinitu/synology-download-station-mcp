import importlib.util
import pathlib
import unittest

spec = importlib.util.spec_from_file_location("release_version", pathlib.Path(__file__).resolve().parents[1] / ".github/scripts/release_version.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

class ReleaseVersionTest(unittest.TestCase):
    def test_initial_and_patch(self):
        self.assertEqual(module.choose_version([], [], []), "v0.0.1")
        self.assertEqual(module.choose_version(["v1.2.9", "v1.3.0-rc.1", "other"], [], []), "v1.2.10")

    def test_branch_bumps_and_priority(self):
        self.assertEqual(module.choose_version(["v1.2.9"], [], ["features/new"]), "v1.3.0")
        self.assertEqual(module.choose_version(["v1.2.9"], [], ["feature/new", "major/api"]), "v2.0.0")
        self.assertEqual(module.choose_version(["v1.2.9"], [], ["breaking/api"]), "v2.0.0")

    def test_retry_reuses_existing_commit_tag(self):
        self.assertEqual(module.choose_version(["v0.1.0", "v0.2.0"], ["v0.1.0"], ["feature/test"]), "v0.1.0")
