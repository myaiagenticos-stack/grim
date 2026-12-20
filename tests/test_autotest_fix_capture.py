"""Auto-test 12/15 fix: screenshot without helper (mss/ImageGrab/xwd)."""
import os, sys, tempfile, unittest
from pathlib import Path
from unittest import mock
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import deps
from hands import system_hands as S

class CaptureFix(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        (self.home / "Pictures").mkdir(parents=True)
        p = mock.patch.dict(os.environ, {"HOME": str(self.home)})
        p.start(); self.addCleanup(p.stop)
        # _dest_guard resolves against real home; point it at tmp via HOME
        self.dest = str(self.home / "Pictures" / "shot.png")

    def _no_tools(self):
        return mock.patch.object(S.shutil, "which", return_value=None)

    def test_mss_fallback_no_helper(self):
        def fake_mss(dest):
            Path(dest).write_bytes(b"png-mss")
        with self._no_tools(), \
             mock.patch.object(deps, "ensure_pip", return_value=(True, "ok")) as ens, \
             mock.patch.object(S, "_capture_mss", side_effect=fake_mss):
            out = S.screenshot(self.dest)
        ens.assert_called_once_with("mss")
        self.assertIn("via mss", out)

    def test_imagegrab_fallback(self):
        def fake_grab(dest):
            Path(dest).write_bytes(b"png-grab")
        with self._no_tools(), \
             mock.patch.object(deps, "ensure_pip", return_value=(False, "no pip")), \
             mock.patch.object(S, "_capture_imagegrab", side_effect=fake_grab):
            out = S.screenshot(self.dest)
        self.assertIn("ImageGrab", out)

    def test_xwd_fallback(self):
        def fake_xwd(dest):
            Path(dest).write_bytes(b"png-xwd")
        which = lambda t: f"/usr/bin/{t}" if t in ("xwd", "convert") else None
        with mock.patch.object(S.shutil, "which", side_effect=which), \
             mock.patch.object(deps, "ensure_pip", return_value=(False, "no pip")), \
             mock.patch.object(S, "_capture_imagegrab",
                               side_effect=RuntimeError("no")), \
             mock.patch.object(S, "_capture_xwd", side_effect=fake_xwd):
            out = S.screenshot(self.dest)
        self.assertIn("xwd+convert", out)

    def test_pip_map_has_mss_httpx_bs4(self):
        for mod in ("mss", "httpx", "bs4"):
            self.assertIn(mod, deps.PIP_PACKAGE)

if __name__ == "__main__":
    unittest.main()
