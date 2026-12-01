"""Tests for settings-related helpers. Run with: python -m unittest -v"""

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import main  # noqa: E402


class Settings(unittest.TestCase):
    def test_aria2c_is_opt_in(self):
        with mock.patch.object(main, "has_aria2c", return_value=True):
            self.assertFalse(main.use_aria2c({}))
            self.assertTrue(main.use_aria2c({"use_aria2c": True}))
        with mock.patch.object(main, "has_aria2c", return_value=False):
            self.assertFalse(main.use_aria2c({"use_aria2c": True}))

    def test_defaults_when_there_is_no_config_file(self):
        with mock.patch.object(main, "CONFIG_PATH", Path("does-not-exist.json")):
            cfg = main.load_config()
        self.assertEqual(cfg["history"], [])
        self.assertFalse(cfg["use_aria2c"])

    def test_human_size(self):
        self.assertEqual(main.human_size(512), "512 B")
        self.assertEqual(main.human_size(1536), "1.5 KB")
        self.assertEqual(main.human_size(12_400_000), "12.4 MB")
        self.assertEqual(main.human_size(-50), "0 B")


class AriaFallback(unittest.TestCase):
    def test_retries_without_aria2c_when_it_fails(self):
        import yt_dlp
        calls = []

        class FakeYDL:
            def __init__(self, opts):
                self.opts = opts

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def extract_info(self, url, download):
                calls.append("external_downloader" in self.opts)
                if "external_downloader" in self.opts:
                    raise yt_dlp.utils.DownloadError("ERROR: aria2c exited with code 1")
                return {"title": "ok"}

        opts = main.build_ydl_opts("best", "mp4", "out", ffmpeg_ok=True, aria_ok=True)
        with mock.patch.object(yt_dlp, "YoutubeDL", FakeYDL):
            self.assertEqual(main.ytdlp_download("https://example.com/v", opts)["title"], "ok")
        self.assertEqual(calls, [True, False])

    def test_other_errors_are_not_retried(self):
        import yt_dlp

        class FailingYDL:
            def __init__(self, opts):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def extract_info(self, url, download):
                raise yt_dlp.utils.DownloadError("ERROR: Unsupported URL")

        with mock.patch.object(yt_dlp, "YoutubeDL", FailingYDL):
            with self.assertRaises(yt_dlp.utils.DownloadError):
                main.ytdlp_download("x", main.build_ydl_opts("best", "mp4", "out", ffmpeg_ok=True, aria_ok=True))


if __name__ == "__main__":
    unittest.main()
