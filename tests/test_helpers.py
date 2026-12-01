"""Tests for the helpers behind each tool. Run with: python -m unittest -v"""

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import main  # noqa: E402


class YtDlpOptions(unittest.TestCase):
    def opts(self, quality, fmt, ffmpeg=True, aria=False):
        return main.build_ydl_opts(quality, fmt, "out", ffmpeg_ok=ffmpeg, aria_ok=aria)

    def test_best_quality_merges_video_and_audio(self):
        o = self.opts("best", "mp4")
        self.assertEqual(o["format"], "bv*+ba/b")
        self.assertEqual(o["merge_output_format"], "mp4")
        self.assertTrue(o["noplaylist"])

    def test_height_limit(self):
        self.assertEqual(self.opts("720p", "mkv")["format"], "bv*[height<=720]+ba/b[height<=720]/b")

    def test_webm_is_not_remuxed(self):
        self.assertNotIn("merge_output_format", self.opts("best", "webm"))

    def test_without_ffmpeg_only_single_files(self):
        o = self.opts("1080p", "mp4", ffmpeg=False)
        self.assertEqual(o["format"], "b[height<=1080]/b")
        self.assertNotIn("merge_output_format", o)

    def test_audio_formats_extract_audio(self):
        for q, fmt in [("audio only", "mp4"), ("best", "mp3"), ("best", "m4a")]:
            o = self.opts(q, fmt)
            self.assertEqual(o["format"], "bestaudio/best")
            self.assertEqual(o["postprocessors"][0]["key"], "FFmpegExtractAudio")
        self.assertEqual(self.opts("audio only", "mp4")["postprocessors"][0]["preferredcodec"], "mp3")

    def test_audio_bitrate_and_lossless_codecs(self):
        o = main.build_ydl_opts("audio only", "flac", "out", ffmpeg_ok=True, aria_ok=False, bitrate="320")
        self.assertEqual(o["postprocessors"][0]["preferredcodec"], "flac")
        self.assertEqual(o["postprocessors"][0]["preferredquality"], "320")

    def test_aria2c_when_available(self):
        self.assertEqual(self.opts("best", "mp4", aria=True)["external_downloader"], "aria2c")
        self.assertNotIn("external_downloader", self.opts("best", "mp4"))

    def test_progress_text(self):
        self.assertEqual(main.format_progress(50, 200, 3_100_000), ("Downloading... 25% - 3.1 MB/s", 0.25))
        self.assertEqual(main.format_progress(1, 2, 512_000)[0], "Downloading... 50% - 512 KB/s")
        self.assertEqual(main.format_progress(5, 0)[1], 0)


class BackgroundRemoval(unittest.TestCase):
    def product_on(self, bg):
        img = Image.new("RGB", (100, 80), bg)
        img.paste((200, 30, 40), (30, 20, 70, 60))  # a red "product" in the middle
        return img

    def test_auto_detects_the_corner_colour(self):
        self.assertEqual(main.detect_bg_color(self.product_on((250, 250, 250))), (250, 250, 250))

    def test_background_becomes_transparent_and_subject_stays(self):
        out = main.remove_background(self.product_on((255, 255, 255)), tolerance=30)
        self.assertEqual(out.mode, "RGBA")
        self.assertEqual(out.getpixel((2, 2))[3], 0)
        self.assertEqual(out.getpixel((50, 40)), (200, 30, 40, 255))

    def test_green_screen_preset(self):
        out = main.remove_background(self.product_on((0, 177, 64)), 40, main.BG_PRESETS["green screen"])
        self.assertEqual(out.getpixel((99, 79))[3], 0)
        self.assertEqual(out.getpixel((40, 30))[3], 255)

    def test_soft_edge_between_tolerance_and_1_8x(self):
        img = Image.new("RGB", (4, 1), (255, 255, 255))
        img.putpixel((1, 0), (215, 255, 255))  # distance 40 from white
        a = main.remove_background(img, tolerance=30, bg_color=(255, 255, 255)).getpixel((1, 0))[3]
        self.assertTrue(0 < a < 255, a)

    def test_existing_transparency_is_kept(self):
        img = Image.new("RGBA", (10, 10), (255, 0, 0, 0))
        out = main.remove_background(img, 30, (255, 255, 255))
        self.assertEqual(out.getpixel((5, 5))[3], 0)


class ImageAndVideoHelpers(unittest.TestCase):
    def test_fit_size_keeps_aspect_ratio(self):
        self.assertEqual(main.fit_size(1920, 1080, "1280"), (1280, 720))
        self.assertEqual(main.fit_size(1920, 1080, None, 540), (960, 540))
        self.assertEqual(main.fit_size(1920, 1080, 100, 100), (100, 100))
        self.assertEqual(main.fit_size(1920, 1080), (960, 540))
        self.assertEqual(main.fit_size(1, 1), (1, 1))

    def test_convert_to_mp4_is_h264_and_web_ready(self):
        cmd = main.convert_command("ffmpeg", "in.mkv", "out.mp4", "mp4", "1280x720")
        self.assertIn("libx264", cmd)
        self.assertIn("+faststart", cmd)
        vf = cmd[cmd.index("-vf") + 1]
        self.assertIn("force_original_aspect_ratio=decrease", vf)
        self.assertEqual(cmd[-2:], ["-y", "out.mp4"])

    def test_gif_uses_a_generated_palette(self):
        vf = main.convert_command("ffmpeg", "in.mp4", "out.gif", "gif")
        vf = vf[vf.index("-vf") + 1]
        self.assertIn("palettegen", vf)
        self.assertIn("scale=480:-1", vf)

    def test_parse_ffmpeg_times(self):
        self.assertEqual(main.parse_ffmpeg_seconds("  Duration: 00:01:02.50, start: 0", "Duration:"), 62.5)
        self.assertEqual(main.parse_ffmpeg_seconds("frame= 10 time=01:00:00.00 bitrate", "time="), 3600)
        self.assertIsNone(main.parse_ffmpeg_seconds("time=N/A", "time="))

    def test_unique_path_never_overwrites(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "a.png"
            self.assertEqual(main.unique_path(p), p)
            p.touch()
            self.assertEqual(main.unique_path(p).name, "a (2).png")
            (Path(d) / "a (2).png").touch()
            self.assertEqual(main.unique_path(p).name, "a (3).png")

    def test_short_error_uses_last_ffmpeg_line(self):
        e = subprocess.CalledProcessError(1, ["ffmpeg"], stderr=b"line one\nin.mp4: No such file or directory\n")
        self.assertEqual(main.short_error(e), "line one in.mp4: No such file or directory")
        self.assertEqual(main.short_error(ValueError("ERROR: Unsupported URL")), "Unsupported URL")
        self.assertTrue(main.short_error(ValueError("x" * 500)).endswith("…"))

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg not installed")
    def test_real_conversion_reports_progress(self):
        with tempfile.TemporaryDirectory() as d:
            src, out = Path(d) / "in.mp4", Path(d) / "out.gif"
            subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                            "testsrc=duration=2:size=320x240:rate=15", "-pix_fmt", "yuv420p", str(src)], check=True)
            seen = []
            main.run_ffmpeg(main.convert_command("ffmpeg", src, out, "gif", "640x360"), seen.append)
            self.assertTrue(out.stat().st_size > 0)
            self.assertTrue(seen and seen[-1] > 0.5, seen)

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg not installed")
    def test_failed_conversion_raises_with_the_reason(self):
        with self.assertRaises(subprocess.CalledProcessError) as ctx:
            main.run_ffmpeg(["ffmpeg", "-hide_banner", "-i", "does-not-exist.mp4", "-y", "x.mp4"])
        self.assertIn("Error opening input file does-not-exist.mp4", main.short_error(ctx.exception))


class QRCodes(unittest.TestCase):
    def test_qr_image(self):
        img = main.make_qr("https://example.com", 10, "#1e3a8a")
        self.assertEqual(img.mode, "RGB")
        self.assertEqual(img.size[0], img.size[1])
        self.assertIn((30, 58, 138), [c for _, c in img.getcolors(10)])

    def test_wifi_payload_escapes_special_characters(self):
        self.assertEqual(main.wifi_qr_text("Home", "pa;ss"), "WIFI:T:WPA;S:Home;P:pa\\;ss;;")
        self.assertEqual(main.wifi_qr_text("Cafe:Guest"), "WIFI:T:nopass;S:Cafe\\:Guest;;")
        self.assertEqual(main.wifi_qr_text("X", "p", "WEP", hidden=True), "WIFI:T:WEP;S:X;P:p;H:true;;")


if __name__ == "__main__":
    unittest.main()
