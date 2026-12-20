import unittest
from hands import browser_hands as b
class Quality(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(b.parse_quality("720p"),720)
        self.assertEqual(b.parse_quality("1080"),1080)
        self.assertEqual(b.parse_quality("auto"),"auto")
        self.assertEqual(b.parse_quality("increase",720),1080)
        self.assertEqual(b.parse_quality("decrease",720),480)
        self.assertEqual(b.parse_quality("max"),2160)
        self.assertIsNone(b.parse_quality("999p"))
    def test_nearest(self):
        self.assertEqual(b.nearest_quality(1080,[144,360,720]),720)
        self.assertEqual(b.nearest_quality(144,[360,720]),360)
    def test_engine_fallback(self):
        import sys, types
        fake=types.ModuleType("patchright"); api=types.ModuleType("patchright.async_api")
        api.async_playwright=lambda: None; fake.async_api=api
        sys.modules["patchright"]=fake; sys.modules["patchright.async_api"]=api
        try:
            f=b._load_engine(); self.assertTrue(callable(f))
            self.assertEqual(b.ENGINE,"patchright")
        finally:
            del sys.modules["patchright"]; del sys.modules["patchright.async_api"]
    def test_click_xy_known(self):
        import inspect; src=inspect.getsource(b._action_inner)+inspect.getsource(b.action)
        self.assertIn("click_xy",src); self.assertIn("mouse.click",src)
        self.assertIn("setPlaybackQualityRange",src)
if __name__=="__main__": unittest.main()
