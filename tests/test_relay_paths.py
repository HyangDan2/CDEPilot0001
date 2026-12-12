"""Path Relay guard: allowed roots, UNC (\\\\tsclient\\D) normalisation, traversal."""

import os
import tempfile
import unittest

from relay.core import _within


class PathGuardTests(unittest.TestCase):
    def test_unc_within_root(self):
        root = r"\\tsclient\D\HCP"
        self.assertTrue(_within(r"\\tsclient\D\HCP\Releases", root))
        self.assertTrue(_within(r"\\TSCLIENT\d\hcp\releases", root))  # Windows paths are case-insensitive
        self.assertFalse(_within(r"\\tsclient\D\HCP-other", root))
        self.assertFalse(_within(r"\\tsclient\D\HCP\..\Secrets", root))
        self.assertFalse(_within(r"\\tsclient\C\HCP\Releases", root))

    def test_drive_paths(self):
        self.assertTrue(_within(r"D:\HCP\Releases", r"D:\HCP"))
        self.assertFalse(_within(r"D:\HCP\..\Windows", r"D:\HCP"))

    def test_posix_paths(self):
        root = tempfile.mkdtemp()
        sub = os.path.join(root, "Releases")
        os.makedirs(sub)
        self.assertTrue(_within(sub, root))
        self.assertFalse(_within(os.path.join(sub, "..", ".."), root))
        link = os.path.join(root, "escape")
        os.symlink("/", link)
        self.assertFalse(_within(link, root))  # a symlink out of the root does not count as inside


if __name__ == "__main__":
    unittest.main()
