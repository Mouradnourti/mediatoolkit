# MediaToolkit — all-in-one media desktop app

MediaToolkit is a Windows desktop app that puts six everyday media tools in one window:

- **Video downloader** from YouTube, TikTok, Instagram, X, Reddit and the other 1,000+ sites yt-dlp supports.
- **Audio extractor**, from a link or a video file.
- **Background remover** with a live before/after preview.
- **Image tools:** resize, compress, convert and watermark images in bulk.
- **Video converter:** to MP4, MKV, WebM, MOV or GIF.
- **QR code generator** with a live preview and a Wi-Fi form.

Everything runs on your computer. Nothing is uploaded.

**Python · CustomTkinter · yt-dlp · FFmpeg · Pillow · NumPy · qrcode**

![Background remover with live preview](docs/screenshots/bg-remover.jpg)

▶ **[Watch the 55-second demo](docs/demo.mp4)**: a real run of every tool. It downloads a video, extracts its audio, removes a background, compresses photos, converts the video to a GIF and makes a Wi-Fi QR code.

## Features

| Tool | What it does |
|---|---|
| **Downloader** | Paste a link and pick the quality (best, 1080p, 720p, 480p, 360p or audio only) and the format (MP4, MKV, WebM, MP3, M4A). Shows live progress and speed. **Batch mode** downloads a list of links; failed links stay in the box so you can retry them. |
| **Audio extractor** | MP3, M4A, WAV or FLAC, at 128–320 kbps, from a link or a local video file. |
| **Background remover** | Auto-detects the background colour, or use the white, black, green-screen or blue-screen presets. A tolerance slider updates a **live before/after preview**. Saves transparent PNGs with soft edges. Can process a whole folder at once. |
| **Image tools** | **Resize** (keeps the aspect ratio). **Compress** (reports the space saved; PNGs are saved as JPEG so they actually shrink). **Convert** to PNG, JPEG, WebP, BMP or ICO. **Watermark** with adjustable opacity. All work in bulk. |
| **Video converter** | MP4, MKV, WebM, MOV or GIF, with **real progress** read from FFmpeg. Resizes without stretching. MP4 files are web-ready (H.264, faststart). GIFs use a generated palette for clean colours. |
| **QR codes** | Links, text, email, phone, SMS, or **Wi-Fi**: type the network name and password and the code updates as you type. Five colours, saved as PNG. |
| **Settings** | Download folder, dark/light/system theme, tool status (FFmpeg, aria2c, yt-dlp version), and download history you can clear. |

New files never overwrite old ones: a second `photo_no_bg.png` is saved as `photo_no_bg (2).png`.

| Downloader | Video converter |
|---|---|
| ![Downloader](docs/screenshots/downloader.jpg) | ![Converter](docs/screenshots/converter.jpg) |

| QR codes | Image tools |
|---|---|
| ![QR code](docs/screenshots/qr.jpg) | ![Image tools](docs/screenshots/image-tools.jpg) |

## Install and run (Windows)

You need **Python 3.10 or newer**. When you install Python, tick "Add Python to PATH".

1. Double-click **`install.bat`**. It installs the Python packages and FFmpeg, through winget or a direct download.
2. Double-click **`run.bat`**. To get a desktop icon, run `create_shortcut.bat`.

Or from a terminal:

```bash
pip install -r requirements.txt
python main.py
```

FFmpeg is needed for audio conversion, 1080p+ downloads (separate video and audio streams merged into one file) and the video converter. Without it, downloads fall back to single-file formats. `python check_setup.py` checks the tools and tries a test download.

**Optional:** [aria2c](https://aria2.github.io/) splits a download over many connections. Turn it on in Settings. It is off by default because YouTube throttles it: in testing it was about 3× slower on YouTube and hid the progress bar. If aria2c fails, the download retries with yt-dlp's own downloader.

## Tests

```bash
python -m unittest discover -s tests -v
```

28 tests. They cover:
- **Download options:** quality and format choices, behaviour with and without FFmpeg, audio formats, and the aria2c fallback.
- **Background remover:** colour detection, transparency, soft edges and presets.
- **Image and video helpers:** resizing, FFmpeg command lines, progress parsing and error messages.
- **QR codes:** Wi-Fi escaping.

Two tests run FFmpeg on a real generated clip.

## How it's built

- **One file, `main.py`.** Each tool is a CustomTkinter frame. The logic lives in plain functions at the top (`build_ydl_opts`, `remove_background`, `convert_command`, `make_qr`…), so the tests run without opening a window.
- **The window never freezes.** Long jobs run in worker threads and post updates back to the UI thread with `after()`.
- **Background removal is vectorised with NumPy.** A 12-megapixel photo takes about 1 second, about 6× faster than the old pixel-by-pixel loop. The live preview runs on a small thumbnail, so it keeps up with the slider.
- **Converter progress** comes from reading FFmpeg's `time=` output against the input's duration.
- **The window sizes itself** to the screen's usable area, so it fits laptops with 125–150 % display scaling.

## Version 2.1: what changed

- **Fixed:** the download progress and speed never showed. The status update passed its text the wrong way, so the label never changed.
- **Fixed:** a failed download left the Download button disabled for good, with no error shown. The error message was read after Python had already cleared it.
- **Fixed:** the Settings page and its Save button were cut off on short screens. The window was also taller than a 1080p screen at 150 % scaling.
- **New:**
  - live before/after preview in the background remover;
  - QR preview and a Wi-Fi form;
  - real converter progress;
  - batch download summary with retry;
  - space saved when compressing;
  - clear history.
- **Changed:**
  - aria2c is now optional (see above).
  - Removed two unused heavy packages (`rembg`, `onnxruntime`), so installing is faster.
  - Added the test suite.

## Use responsibly

Only download content you own, that is in the public domain, or that the owner allows you to download. Respect each platform's terms of service and copyright law.

## Author

**Mourad Nourti** — [Portfolio](https://mouradnourti.github.io/Portfolio/) · [LinkedIn](https://www.linkedin.com/in/mourad-nourti-106b57246/)

Atlas Naturals is a fictional brand used for the demo images. The demo download is "Me at the zoo", the first video uploaded to YouTube.
