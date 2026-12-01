"""MediaToolkit - All-in-one Media Downloader & Toolkit"""

import customtkinter as ctk
import tkinter as tk
from tkinter import filedialog, messagebox
import threading
import json
import os
import sys
import subprocess
import shutil
from pathlib import Path
from datetime import datetime
from io import BytesIO

APP_NAME = "MediaToolkit"
VERSION = "2.1.0"

ACCENT = "#6C5CE7"
ACCENT_HOVER = "#5A4BD1"
ACCENT_LIGHT = "#A29BFE"
SIDEBAR_BG = "#1E1E2E"
SIDEBAR_HOVER = "#2D2D44"
SIDEBAR_ACTIVE = "#6C5CE7"
CARD_BG = ("gray92", "gray17")
SUCCESS_COLOR = "#00B894"
ERROR_COLOR = "#FF6B6B"
MUTED = ("gray50", "gray60")
APP_DIR = Path(__file__).parent
CONFIG_PATH = APP_DIR / "config.json"
FFMPEG_DIR = APP_DIR / "ffmpeg"
DEFAULT_DOWNLOAD = Path.home() / "Downloads" / "MediaToolkit"

def _find_winget_tool_dirs():
    """Scan WinGet packages for tool binaries."""
    pkgs = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Packages"
    dirs = set()
    if pkgs.exists():
        for exe in pkgs.rglob("*.exe"):
            if exe.name.lower() in ("deno.exe", "aria2c.exe", "ffmpeg.exe", "ffprobe.exe"):
                dirs.add(str(exe.parent))
    return dirs


EXTRA_PATHS = [
    str(FFMPEG_DIR),
    str(Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Links"),
    str(Path.home() / ".deno" / "bin"),
]
EXTRA_PATHS.extend(_find_winget_tool_dirs())

for extra_dir in EXTRA_PATHS:
    if Path(extra_dir).exists() and extra_dir not in os.environ["PATH"]:
        os.environ["PATH"] = extra_dir + os.pathsep + os.environ["PATH"]


def load_config():
    defaults = {
        "download_dir": str(DEFAULT_DOWNLOAD),
        "theme": "dark",
        "use_aria2c": False,
        "default_video_quality": "best",
        "history": [],
    }
    if CONFIG_PATH.exists():
        try:
            with open(CONFIG_PATH, "r") as f:
                saved = json.load(f)
            defaults.update(saved)
        except Exception:
            pass
    return defaults


def save_config(cfg):
    with open(CONFIG_PATH, "w") as f:
        json.dump(cfg, f, indent=2)


def has_ffmpeg():
    return shutil.which("ffmpeg") is not None or (FFMPEG_DIR / "ffmpeg.exe").exists()


def has_aria2c():
    return shutil.which("aria2c") is not None


def use_aria2c(config):
    """aria2c is opt-in: it splits big downloads into many connections, but YouTube throttles it."""
    return bool(config.get("use_aria2c")) and has_aria2c()


def ffmpeg_exe():
    local = FFMPEG_DIR / "ffmpeg.exe"
    return str(local) if local.exists() else "ffmpeg"


# ---------------------------------------------------------------------------
# PURE HELPERS (no UI; covered by tests/)
# ---------------------------------------------------------------------------
QUALITY_HEIGHTS = {"1080p": 1080, "720p": 720, "480p": 480, "360p": 360}
ARIA2C_ARGS = [
    "--max-connection-per-server=16", "--min-split-size=1M", "--split=16",
    "--max-concurrent-downloads=16", "--file-allocation=none",
    "--optimize-concurrent-downloads=true", "--summary-interval=0",
    "--console-log-level=error", "--disable-ipv6=true",
]


def build_ydl_opts(quality, fmt, dl_dir, *, ffmpeg_ok, aria_ok, progress_hook=None,
                   bitrate="192", playlist=False):
    """yt-dlp options for a quality ("best", "720p", "audio only"...) and output format."""
    opts = {
        "outtmpl": os.path.join(dl_dir, "%(title).150B.%(ext)s"),
        "noplaylist": not playlist,
        "quiet": True,
        "noprogress": True,
        "no_warnings": True,
        "concurrent_fragment_downloads": 8,
        "retries": 10,
        "fragment_retries": 10,
        "socket_timeout": 15,
    }
    if progress_hook:
        opts["progress_hooks"] = [progress_hook]
    if aria_ok:
        opts["external_downloader"] = "aria2c"
        opts["external_downloader_args"] = {"default": ARIA2C_ARGS}
    if ffmpeg_ok and (FFMPEG_DIR / "ffmpeg.exe").exists():
        opts["ffmpeg_location"] = str(FFMPEG_DIR)

    audio = quality == "audio only" or fmt in ("mp3", "m4a", "wav", "flac")
    if audio:
        opts["format"] = "bestaudio/best"
        if ffmpeg_ok:
            opts["postprocessors"] = [{
                "key": "FFmpegExtractAudio",
                "preferredcodec": fmt if fmt in ("mp3", "m4a", "wav", "flac") else "mp3",
                "preferredquality": str(bitrate),
            }]
        return opts

    h = QUALITY_HEIGHTS.get(quality)
    if ffmpeg_ok:
        # Separate video + audio streams, merged by ffmpeg (needed for anything above 720p on YouTube).
        opts["format"] = f"bv*[height<={h}]+ba/b[height<={h}]/b" if h else "bv*+ba/b"
        if fmt != "webm":
            opts["merge_output_format"] = fmt
    else:
        # Without ffmpeg only single files (video and audio together) can be saved.
        opts["format"] = f"b[height<={h}]/b" if h else "b"
    return opts


def ytdlp_download(url, opts):
    """Downloads with yt-dlp and returns the info dict. If aria2c fails, retries once with yt-dlp's own downloader."""
    import yt_dlp
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            return ydl.extract_info(url, download=True)
    except yt_dlp.utils.DownloadError as e:
        if "aria2c" not in str(e) or "external_downloader" not in opts:
            raise
        opts = {k: v for k, v in opts.items() if not k.startswith("external_downloader")}
        with yt_dlp.YoutubeDL(opts) as ydl:
            return ydl.extract_info(url, download=True)


def human_size(n):
    """1536 -> "1.5 KB"; negative sizes count as nothing saved."""
    n = max(0, n)
    for unit in ("B", "KB", "MB"):
        if n < 1000 or unit == "MB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1000


def format_progress(downloaded, total, speed=None):
    """"Downloading... 42% - 3.1 MB/s" text and the 0..1 fraction."""
    pct = downloaded / total if total else 0
    speed_str = ""
    if speed:
        speed_str = f" - {speed / 1_000_000:.1f} MB/s" if speed >= 1_000_000 else f" - {speed / 1_000:.0f} KB/s"
    return f"Downloading... {pct * 100:.0f}%{speed_str}", pct


def detect_bg_color(img):
    """Average colour of the four corners of an RGB(A) image."""
    import numpy as np
    a = np.asarray(img.convert("RGB"), dtype=np.float32)
    h, w = a.shape[:2]
    s = max(1, min(w, h) // 20)
    corners = np.concatenate([
        a[:s, :s].reshape(-1, 3), a[:s, -s:].reshape(-1, 3),
        a[-s:, :s].reshape(-1, 3), a[-s:, -s:].reshape(-1, 3),
    ])
    return tuple(int(v) for v in corners.mean(axis=0))


def remove_background(img, tolerance=30, bg_color=None):
    """Makes the background colour transparent, with a soft edge.

    Pixels closer than `tolerance` to the background colour become transparent; pixels up to
    1.8x that distance fade in, which keeps the edges smooth.
    """
    import numpy as np
    from PIL import Image
    img = img.convert("RGBA")
    if bg_color is None:
        bg_color = detect_bg_color(img)
    a = np.asarray(img).copy()
    rgb = a[..., :3].astype(np.float32)
    dist = np.sqrt(((rgb - np.array(bg_color, dtype=np.float32)) ** 2).sum(axis=-1))
    fade = np.clip((dist - tolerance) / (tolerance * 0.8), 0, 1) * 255
    a[..., 3] = np.minimum(a[..., 3], fade.astype(np.uint8))
    return Image.fromarray(a, "RGBA")


def fit_size(ow, oh, w=None, h=None):
    """New size for a resize: keeps the aspect ratio when only one side is given; half size when none."""
    if w and h:
        return int(w), int(h)
    if w:
        return int(w), max(1, round(oh * int(w) / ow))
    if h:
        return max(1, round(ow * int(h) / oh)), int(h)
    return max(1, ow // 2), max(1, oh // 2)


def convert_command(ffmpeg, src, out, fmt, res="original"):
    """ffmpeg command line to convert a video to another format and, optionally, size."""
    cmd = [ffmpeg, "-hide_banner", "-i", str(src)]
    if fmt == "gif":
        scale = f"scale={res.replace('x', ':')}" if res != "original" else "scale=480:-1"
        # Two-pass palette in one filter graph: much better colours than ffmpeg's default GIF palette.
        cmd += ["-vf", f"fps=15,{scale}:flags=lanczos,split[a][b];[a]palettegen[p];[b][p]paletteuse", "-loop", "0"]
    elif res != "original":
        w, h = res.split("x")
        # Fit inside the box without stretching; sizes stay even for H.264.
        cmd += ["-vf", f"scale={w}:{h}:force_original_aspect_ratio=decrease,scale=trunc(iw/2)*2:trunc(ih/2)*2"]
    if fmt in ("mp4", "mov", "mkv"):
        cmd += ["-c:v", "libx264", "-preset", "fast", "-crf", "22", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k"]
        if fmt in ("mp4", "mov"):
            cmd += ["-movflags", "+faststart"]
    elif fmt == "webm":
        cmd += ["-c:v", "libvpx-vp9", "-crf", "32", "-b:v", "0", "-c:a", "libopus"]
    cmd += ["-y", str(out)]
    return cmd


def parse_ffmpeg_seconds(text, key):
    """Seconds from "Duration: 00:01:02.50" or "time=00:00:10.00" in ffmpeg's output, or None."""
    import re
    m = re.search(key + r"\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text)
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else None


def run_ffmpeg(cmd, on_progress=None):
    """Runs ffmpeg, calling on_progress(0..1) as it reads the "time=" stats. Raises CalledProcessError on failure."""
    with subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as proc:
        return _follow_ffmpeg(proc, cmd, on_progress)


def _follow_ffmpeg(proc, cmd, on_progress):
    duration, buf, log = None, b"", []
    while True:
        chunk = proc.stderr.read(256)
        if not chunk:
            break
        buf += chunk
        *parts, buf = buf.replace(b"\r", b"\n").split(b"\n")
        for raw in parts:
            line = raw.decode(errors="ignore")
            log.append(line)
            if duration is None:
                duration = parse_ffmpeg_seconds(line, "Duration:")
            t = parse_ffmpeg_seconds(line, "time=")
            if on_progress and duration and t is not None:
                on_progress(min(1.0, t / duration))
    log.append(buf.decode(errors="ignore"))
    if proc.wait() != 0:
        raise subprocess.CalledProcessError(proc.returncode, cmd, stderr="\n".join(log[-20:]).encode())


def make_qr(text, box_size=10, color="black"):
    """QR code as a PIL image (high error correction, so it still scans when printed small)."""
    import qrcode
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_H, box_size=int(box_size), border=4)
    qr.add_data(text)
    qr.make(fit=True)
    return qr.make_image(fill_color=color, back_color="white").convert("RGB")


def wifi_qr_text(ssid, password="", security="WPA", hidden=False):
    """Wi-Fi QR payload, with the characters the format reserves escaped."""
    esc = lambda s: "".join("\\" + c if c in '\\;,":' else c for c in s)
    t = "nopass" if not password else security
    return f"WIFI:T:{t};S:{esc(ssid)};" + (f"P:{esc(password)};" if password else "") + ("H:true;" if hidden else "") + ";"


def unique_path(path):
    """`path`, or `name (2).ext`, `name (3).ext`... if it already exists, so results never overwrite files."""
    p = Path(path)
    n = 2
    while p.exists():
        p = p.with_name(f"{Path(path).stem} ({n}){Path(path).suffix}")
        n += 1
    return p


def short_error(e, limit=120):
    """One readable line for the status bar (ffmpeg's last stderr line, or the exception text)."""
    if isinstance(e, subprocess.CalledProcessError) and e.stderr:
        import re
        lines = [re.sub(r"^\[[^\]]*@ [0-9a-fx]+\]\s*", "", l).strip()
                 for l in e.stderr.decode(errors="ignore").splitlines() if l.strip()]
        # ffmpeg ends with a generic line ("Error opening input files: ..."); the one before names the file.
        text = " ".join(lines[-2:]) if lines else str(e)
    else:
        text = str(e)
    text = text.replace("ERROR: ", "").strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def image_preview(img, box=(220, 220), checker=True):
    """A thumbnail for the UI; transparent areas are shown on a checkerboard."""
    from PIL import Image
    img = img.copy()
    img.thumbnail(box)
    if img.mode == "RGBA" and checker:
        bg = Image.new("RGB", img.size, (255, 255, 255))
        tile = 10
        from PIL import ImageDraw
        d = ImageDraw.Draw(bg)
        for y in range(0, img.size[1], tile):
            for x in range(0, img.size[0], tile):
                if (x // tile + y // tile) % 2:
                    d.rectangle([x, y, x + tile - 1, y + tile - 1], fill=(222, 222, 230))
        bg.paste(img, mask=img.split()[3])
        img = bg
    return ctk.CTkImage(light_image=img, dark_image=img, size=img.size)


# ---------------------------------------------------------------------------
# SIDEBAR
# ---------------------------------------------------------------------------
class Sidebar(ctk.CTkFrame):
    TABS = [
        ("downloader", "Downloader", "⬇"),
        ("audio", "Audio Extract", "♫"),
        ("bg_remover", "BG Remover", "✂"),
        ("image_tools", "Image Tools", "🖼"),
        ("converter", "Converter", "⇄"),
        ("qr_code", "QR Code", "▣"),
    ]

    def __init__(self, master, switch_callback):
        super().__init__(master, width=220, corner_radius=0, fg_color=SIDEBAR_BG)
        self.switch = switch_callback
        self.buttons = {}
        self.grid_propagate(False)

        # Logo area
        logo_frame = ctk.CTkFrame(self, fg_color="transparent")
        logo_frame.pack(fill="x", padx=20, pady=(28, 0))
        ctk.CTkLabel(
            logo_frame, text="▶", font=ctk.CTkFont(size=28),
            text_color=ACCENT_LIGHT,
        ).pack(side="left", padx=(0, 8))
        ctk.CTkLabel(
            logo_frame, text=APP_NAME,
            font=ctk.CTkFont(size=20, weight="bold"), text_color="white",
        ).pack(side="left")

        ctk.CTkLabel(
            self, text=f"v{VERSION}  •  All-in-One",
            font=ctk.CTkFont(size=11), text_color="#888",
        ).pack(anchor="w", padx=24, pady=(4, 24))

        # Separator
        ctk.CTkFrame(self, height=1, fg_color="#333").pack(fill="x", padx=16, pady=(0, 12))

        ctk.CTkLabel(
            self, text="TOOLS", font=ctk.CTkFont(size=10, weight="bold"),
            text_color="#666",
        ).pack(anchor="w", padx=24, pady=(4, 6))

        for key, label, icon in self.TABS:
            btn = ctk.CTkButton(
                self,
                text=f"  {icon}   {label}",
                font=ctk.CTkFont(size=13),
                anchor="w",
                height=40,
                corner_radius=10,
                fg_color="transparent",
                text_color="#B0B0B0",
                hover_color=SIDEBAR_HOVER,
                command=lambda k=key: self._select(k),
            )
            btn.pack(fill="x", padx=12, pady=2)
            self.buttons[key] = btn

        # Push settings to bottom
        spacer = ctk.CTkFrame(self, fg_color="transparent", height=1)  # default height is 200, which pushed Settings off short windows
        spacer.pack(fill="both", expand=True)

        ctk.CTkFrame(self, height=1, fg_color="#333").pack(fill="x", padx=16, pady=(0, 8))

        settings_btn = ctk.CTkButton(
            self,
            text="  ⚙   Settings",
            font=ctk.CTkFont(size=13),
            anchor="w",
            height=40,
            corner_radius=10,
            fg_color="transparent",
            text_color="#888",
            hover_color=SIDEBAR_HOVER,
            command=lambda: self._select("settings"),
        )
        settings_btn.pack(fill="x", padx=12, pady=(0, 16))
        self.buttons["settings"] = settings_btn

    def _select(self, key):
        for k, btn in self.buttons.items():
            if k == key:
                btn.configure(fg_color=SIDEBAR_ACTIVE, text_color="white")
            else:
                btn.configure(
                    fg_color="transparent",
                    text_color="#B0B0B0" if k != "settings" else "#888",
                )
        self.switch(key)

    def select_default(self):
        self._select("downloader")


# ---------------------------------------------------------------------------
# DOWNLOADER TAB
# ---------------------------------------------------------------------------
class DownloaderTab(ctk.CTkFrame):
    def __init__(self, master, config):
        super().__init__(master, fg_color="transparent")
        self.config = config
        self._build_ui()

    def _build_ui(self):
        ctk.CTkLabel(
            self, text="Media Downloader",
            font=ctk.CTkFont(size=26, weight="bold"),
        ).pack(pady=(10, 2), anchor="w", padx=8)
        ctk.CTkLabel(
            self,
            text="YouTube • TikTok • Instagram • Twitter/X • Reddit • 1000+ sites",
            font=ctk.CTkFont(size=12), text_color=MUTED,
        ).pack(anchor="w", padx=8, pady=(0, 16))

        # URL card
        url_card = ctk.CTkFrame(self, corner_radius=12, fg_color=CARD_BG)
        url_card.pack(fill="x", padx=4, pady=(0, 8))
        url_inner = ctk.CTkFrame(url_card, fg_color="transparent")
        url_inner.pack(fill="x", padx=16, pady=16)
        self.url_entry = ctk.CTkEntry(
            url_inner, placeholder_text="Paste video or media URL here...",
            height=42, corner_radius=10, font=ctk.CTkFont(size=13),
        )
        self.url_entry.pack(fill="x", pady=(0, 12))

        opts_frame = ctk.CTkFrame(url_inner, fg_color="transparent")
        opts_frame.pack(fill="x")
        ctk.CTkLabel(opts_frame, text="Quality:", text_color=MUTED).pack(side="left", padx=(0, 6))
        self.quality_var = ctk.StringVar(value="best")
        ctk.CTkOptionMenu(
            opts_frame, variable=self.quality_var,
            values=["best", "1080p", "720p", "480p", "360p", "audio only"],
            width=130, corner_radius=8, fg_color=ACCENT, button_color=ACCENT_HOVER,
        ).pack(side="left", padx=(0, 20))
        ctk.CTkLabel(opts_frame, text="Format:", text_color=MUTED).pack(side="left", padx=(0, 6))
        self.format_var = ctk.StringVar(value="mp4")
        ctk.CTkOptionMenu(
            opts_frame, variable=self.format_var,
            values=["mp4", "mkv", "webm", "mp3", "m4a"],
            width=100, corner_radius=8, fg_color=ACCENT, button_color=ACCENT_HOVER,
        ).pack(side="left")

        # Progress
        self.progress = ctk.CTkProgressBar(self, corner_radius=6, progress_color=ACCENT)
        self.progress.pack(fill="x", padx=8, pady=(8, 0))
        self.progress.set(0)
        self.status_label = ctk.CTkLabel(
            self, text="Ready", font=ctk.CTkFont(size=12), text_color=MUTED,
        )
        self.status_label.pack(anchor="w", padx=8, pady=(4, 8))

        # Buttons
        btn_frame = ctk.CTkFrame(self, fg_color="transparent")
        btn_frame.pack(fill="x", padx=4)
        self.dl_btn = ctk.CTkButton(
            btn_frame, text="↓  Download",
            font=ctk.CTkFont(size=14, weight="bold"), height=44,
            corner_radius=10, fg_color=ACCENT, hover_color=ACCENT_HOVER,
            command=self.start_download,
        )
        self.dl_btn.pack(side="left", padx=(0, 8))
        ctk.CTkButton(
            btn_frame, text="📁  Open Folder", height=44, corner_radius=10,
            fg_color=("gray78", "gray28"), hover_color=("gray68", "gray35"),
            command=self.open_folder,
        ).pack(side="left", padx=(0, 8))
        ctk.CTkButton(
            btn_frame, text="📋  Paste", height=44, width=90, corner_radius=10,
            fg_color=("gray78", "gray28"), hover_color=("gray68", "gray35"),
            command=self.paste_url,
        ).pack(side="left")

        # Batch card
        batch_card = ctk.CTkFrame(self, corner_radius=12, fg_color=CARD_BG)
        batch_card.pack(fill="both", padx=4, pady=(16, 4), expand=True)
        ctk.CTkLabel(
            batch_card, text="  Batch Download",
            font=ctk.CTkFont(size=14, weight="bold"),
        ).pack(anchor="w", padx=12, pady=(12, 4))
        ctk.CTkLabel(
            batch_card, text="  One URL per line", font=ctk.CTkFont(size=11),
            text_color=MUTED,
        ).pack(anchor="w", padx=12, pady=(0, 8))
        self.batch_text = ctk.CTkTextbox(batch_card, height=100, corner_radius=8)
        self.batch_text.pack(fill="both", padx=12, expand=True)
        self.batch_btn = ctk.CTkButton(
            batch_card, text="Download All", height=38, corner_radius=8,
            fg_color=ACCENT, hover_color=ACCENT_HOVER, command=self.start_batch,
        )
        self.batch_btn.pack(anchor="w", padx=12, pady=12)

    def paste_url(self):
        try:
            clip = self.clipboard_get()
            self.url_entry.delete(0, "end")
            self.url_entry.insert(0, clip.strip())
        except Exception:
            pass

    def open_folder(self):
        dl_dir = self.config["download_dir"]
        Path(dl_dir).mkdir(parents=True, exist_ok=True)
        os.startfile(dl_dir)

    def _get_ydl_opts(self):
        dl_dir = self.config["download_dir"]
        Path(dl_dir).mkdir(parents=True, exist_ok=True)
        return build_ydl_opts(
            self.quality_var.get(), self.format_var.get(), dl_dir,
            ffmpeg_ok=has_ffmpeg(), aria_ok=use_aria2c(self.config), progress_hook=self._progress_hook,
        )

    def _set_status(self, text):
        self.after(0, lambda: self.status_label.configure(text=text))

    def _progress_hook(self, d):
        if d["status"] == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            if total > 0:
                text, pct = format_progress(d.get("downloaded_bytes", 0), total, d.get("speed"))
                prefix = self._batch_prefix
                self.after(0, self.progress.set, pct if not prefix else self.progress.get())
                self._set_status(prefix + text)
        elif d["status"] == "finished":
            if not self._batch_prefix:
                self.after(0, self.progress.set, 1.0)
            self._set_status(self._batch_prefix + "Processing...")

    _batch_prefix = ""

    def _remember(self, title, url):
        self.config.setdefault("history", []).insert(
            0, {"title": title, "url": url, "date": datetime.now().isoformat(timespec="seconds")}
        )
        self.config["history"] = self.config["history"][:100]
        save_config(self.config)

    def start_download(self):
        url = self.url_entry.get().strip()
        if not url:
            messagebox.showwarning("No URL", "Please paste a URL first.")
            return
        self.dl_btn.configure(state="disabled")
        self.progress.set(0)
        self.status_label.configure(text="Starting download...")
        threading.Thread(target=self._download_worker, args=(url,), daemon=True).start()

    def _download_worker(self, url):
        try:
            import yt_dlp

            info = ytdlp_download(url, self._get_ydl_opts())
            title = info.get("title", "Unknown")
            self._remember(title, url)
            msg, error = f"Done: {title}", False
        except Exception as e:
            msg, error = f"Error: {short_error(e)}", True
        self.after(0, lambda: self._finish_download(msg, error))

    def _finish_download(self, msg, error=False):
        self.status_label.configure(text=msg, text_color=ERROR_COLOR if error else SUCCESS_COLOR)
        self.after(6000, lambda: self.status_label.configure(text_color=MUTED))
        self.dl_btn.configure(state="normal")
        if not error:
            self.url_entry.delete(0, "end")
        self.progress.set(0)

    def start_batch(self):
        text = self.batch_text.get("1.0", "end").strip()
        urls = [u.strip() for u in text.splitlines() if u.strip()]
        if not urls:
            messagebox.showwarning("Empty", "Paste URLs in the text box first, one per line.")
            return
        self.batch_btn.configure(state="disabled")
        self.dl_btn.configure(state="disabled")
        self.progress.set(0)
        self.status_label.configure(text=f"Batch: 0/{len(urls)} done")
        threading.Thread(target=self._batch_worker, args=(urls,), daemon=True).start()

    def _batch_worker(self, urls):
        import yt_dlp

        opts = self._get_ydl_opts()
        failed = []
        for i, url in enumerate(urls, 1):
            self._batch_prefix = f"[{i}/{len(urls)}] "
            self._set_status(self._batch_prefix + "Starting...")
            try:
                info = ytdlp_download(url, opts)
                self._remember(info.get("title", "Unknown"), url)
            except Exception:
                failed.append(url)
            self.after(0, self.progress.set, i / len(urls))
        self._batch_prefix = ""
        self.after(0, lambda: self._finish_batch(len(urls), failed))

    def _finish_batch(self, count, failed):
        ok = count - len(failed)
        msg = f"Batch complete: {ok}/{count} downloaded"
        if failed:
            msg += f" - {len(failed)} failed (left in the box)"
        self.status_label.configure(text=msg, text_color=ERROR_COLOR if failed else SUCCESS_COLOR)
        self.after(6000, lambda: self.status_label.configure(text_color=MUTED))
        self.batch_btn.configure(state="normal")
        self.dl_btn.configure(state="normal")
        self.batch_text.delete("1.0", "end")
        if failed:
            self.batch_text.insert("1.0", "\n".join(failed))
        self.progress.set(0)


# ---------------------------------------------------------------------------
# AUDIO EXTRACTOR TAB
# ---------------------------------------------------------------------------
class AudioTab(ctk.CTkFrame):
    def __init__(self, master, config):
        super().__init__(master, fg_color="transparent")
        self.config = config
        self._build_ui()

    def _build_ui(self):
        ctk.CTkLabel(
            self, text="Audio Extractor",
            font=ctk.CTkFont(size=26, weight="bold"),
        ).pack(pady=(10, 2), anchor="w", padx=8)
        ctk.CTkLabel(
            self, text="Extract audio from any video file or URL",
            font=ctk.CTkFont(size=12), text_color=MUTED,
        ).pack(anchor="w", padx=8, pady=(0, 16))

        # Source card
        src_card = ctk.CTkFrame(self, corner_radius=12, fg_color=CARD_BG)
        src_card.pack(fill="x", padx=4, pady=(0, 8))
        src_inner = ctk.CTkFrame(src_card, fg_color="transparent")
        src_inner.pack(fill="x", padx=16, pady=16)

        ctk.CTkLabel(src_inner, text="From URL", font=ctk.CTkFont(size=13, weight="bold")).pack(anchor="w", pady=(0, 4))
        self.url_entry = ctk.CTkEntry(
            src_inner, placeholder_text="Paste video URL...", height=40, corner_radius=10,
        )
        self.url_entry.pack(fill="x", pady=(0, 12))

        ctk.CTkLabel(src_inner, text="Or from file", font=ctk.CTkFont(size=13, weight="bold")).pack(anchor="w", pady=(0, 4))
        file_row = ctk.CTkFrame(src_inner, fg_color="transparent")
        file_row.pack(fill="x")
        self.file_entry = ctk.CTkEntry(
            file_row, placeholder_text="Browse a local video file...", height=40, corner_radius=10,
        )
        self.file_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        ctk.CTkButton(
            file_row, text="Browse", width=90, corner_radius=8,
            fg_color=("gray78", "gray28"), hover_color=("gray68", "gray35"),
            command=self.browse_file,
        ).pack(side="left")

        # Options
        opts = ctk.CTkFrame(self, fg_color="transparent")
        opts.pack(fill="x", padx=8, pady=8)
        ctk.CTkLabel(opts, text="Format:", text_color=MUTED).pack(side="left", padx=(0, 6))
        self.fmt_var = ctk.StringVar(value="mp3")
        ctk.CTkOptionMenu(
            opts, variable=self.fmt_var, values=["mp3", "m4a", "wav", "flac"],
            width=100, corner_radius=8, fg_color=ACCENT, button_color=ACCENT_HOVER,
        ).pack(side="left", padx=(0, 16))
        ctk.CTkLabel(opts, text="Bitrate:", text_color=MUTED).pack(side="left", padx=(0, 6))
        self.bitrate_var = ctk.StringVar(value="192")
        ctk.CTkOptionMenu(
            opts, variable=self.bitrate_var, values=["128", "192", "256", "320"],
            width=90, corner_radius=8, fg_color=ACCENT, button_color=ACCENT_HOVER,
        ).pack(side="left")

        self.progress = ctk.CTkProgressBar(self, corner_radius=6, progress_color=ACCENT)
        self.progress.pack(fill="x", padx=8, pady=(8, 0))
        self.progress.set(0)
        self.status = ctk.CTkLabel(self, text="Ready", text_color=MUTED)
        self.status.pack(anchor="w", padx=8, pady=(4, 8))

        self.extract_btn = ctk.CTkButton(
            self, text="♫  Extract Audio",
            font=ctk.CTkFont(size=14, weight="bold"), height=44,
            corner_radius=10, fg_color=ACCENT, hover_color=ACCENT_HOVER,
            command=self.start_extract,
        )
        self.extract_btn.pack(anchor="w", padx=4)

    def browse_file(self):
        path = filedialog.askopenfilename(
            filetypes=[("Video files", "*.mp4 *.mkv *.avi *.webm *.mov *.flv *.wmv")]
        )
        if path:
            self.file_entry.delete(0, "end")
            self.file_entry.insert(0, path)

    def start_extract(self):
        url = self.url_entry.get().strip()
        filepath = self.file_entry.get().strip()
        if not url and not filepath:
            messagebox.showwarning("Input needed", "Provide a URL or select a file.")
            return
        self.extract_btn.configure(state="disabled")
        self.progress.set(0)
        self.status.configure(text="Extracting audio...")
        threading.Thread(
            target=self._extract_worker, args=(url, filepath), daemon=True
        ).start()

    def _progress_hook(self, d):
        if d["status"] == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            if total > 0:
                text, pct = format_progress(d.get("downloaded_bytes", 0), total, d.get("speed"))
                self.after(0, self.progress.set, pct)
                self.after(0, lambda: self.status.configure(text=text))
        elif d["status"] == "finished":
            self.after(0, lambda: self.status.configure(text="Converting to audio..."))

    def _extract_worker(self, url, filepath):
        try:
            dl_dir = self.config["download_dir"]
            Path(dl_dir).mkdir(parents=True, exist_ok=True)
            fmt, bitrate = self.fmt_var.get(), self.bitrate_var.get()

            if url:
                import yt_dlp

                opts = build_ydl_opts("audio only", fmt, dl_dir, ffmpeg_ok=has_ffmpeg(), aria_ok=use_aria2c(self.config),
                                      progress_hook=self._progress_hook, bitrate=bitrate)
                info = ytdlp_download(url, opts)
                msg = f"Saved: {info.get('title', 'audio')}.{fmt if has_ffmpeg() else info.get('ext', '')}"
            else:
                if not has_ffmpeg():
                    raise RuntimeError("ffmpeg is needed to convert local files (run install.bat)")
                out = unique_path(os.path.join(dl_dir, f"{Path(filepath).stem}.{fmt}"))
                self.after(0, self.progress.set, 0.4)
                cmd = [ffmpeg_exe(), "-hide_banner", "-i", filepath, "-vn"]
                if fmt in ("mp3", "m4a"):
                    cmd += ["-b:a", f"{bitrate}k"]
                subprocess.run(cmd + ["-y", str(out)], check=True, capture_output=True,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                msg = f"Saved: {out.name}"
            result = (msg, False)
        except subprocess.CalledProcessError as e:
            result = (f"Error: {short_error(e)}", True)
        except Exception as e:
            result = (f"Error: {short_error(e)}", True)
        self.after(0, lambda: self._finish_extract(*result))

    def _finish_extract(self, msg, error=False):
        self.status.configure(text=msg, text_color=ERROR_COLOR if error else SUCCESS_COLOR)
        self.after(6000, lambda: self.status.configure(text_color=MUTED))
        self.extract_btn.configure(state="normal")
        if not error:
            self.url_entry.delete(0, "end")
            self.file_entry.delete(0, "end")
        self.progress.set(0)


# ---------------------------------------------------------------------------
# BACKGROUND REMOVER TAB
# ---------------------------------------------------------------------------
BG_PRESETS = {"white": (255, 255, 255), "black": (0, 0, 0), "green screen": (0, 177, 64), "blue screen": (0, 71, 187)}
IMAGE_TYPES = [("Images", "*.png *.jpg *.jpeg *.webp *.bmp *.tiff")]


class BGRemoverTab(ctk.CTkFrame):
    def __init__(self, master, config):
        super().__init__(master, fg_color="transparent")
        self.config = config
        self.input_path = None
        self.source = None      # the opened image, reused by the live preview
        self._preview_job = None
        self._build_ui()

    def _build_ui(self):
        ctk.CTkLabel(
            self, text="Background Remover",
            font=ctk.CTkFont(size=26, weight="bold"),
        ).pack(pady=(10, 2), anchor="w", padx=8)
        ctk.CTkLabel(
            self, text="Remove solid or studio backgrounds from product photos, logos and screenshots",
            font=ctk.CTkFont(size=12), text_color=MUTED,
        ).pack(anchor="w", padx=8, pady=(0, 16))

        # File card
        file_card = ctk.CTkFrame(self, corner_radius=12, fg_color=CARD_BG)
        file_card.pack(fill="x", padx=4, pady=(0, 8))
        file_inner = ctk.CTkFrame(file_card, fg_color="transparent")
        file_inner.pack(fill="x", padx=16, pady=16)
        self.file_label = ctk.CTkEntry(
            file_inner, placeholder_text="Select an image...", height=40, corner_radius=10,
        )
        self.file_label.pack(side="left", fill="x", expand=True, padx=(0, 8))
        ctk.CTkButton(
            file_inner, text="Browse", width=100, corner_radius=8,
            fg_color=("gray78", "gray28"), hover_color=("gray68", "gray35"),
            command=self.browse,
        ).pack(side="left")

        # Options card
        opts_card = ctk.CTkFrame(self, corner_radius=12, fg_color=CARD_BG)
        opts_card.pack(fill="x", padx=4, pady=(0, 8))
        opts = ctk.CTkFrame(opts_card, fg_color="transparent")
        opts.pack(fill="x", padx=16, pady=12)
        ctk.CTkLabel(opts, text="Tolerance:", text_color=MUTED).pack(side="left", padx=(0, 6))
        self.tolerance_slider = ctk.CTkSlider(
            opts, from_=10, to=100, width=180,
            button_color=ACCENT, progress_color=ACCENT,
        )
        self.tolerance_slider.set(30)
        self.tolerance_slider.pack(side="left", padx=(0, 4))
        self.tol_label = ctk.CTkLabel(opts, text="30", font=ctk.CTkFont(weight="bold"), width=28)
        self.tol_label.pack(side="left", padx=(0, 16))
        self.tolerance_slider.configure(command=self._on_tolerance)
        ctk.CTkLabel(opts, text="BG Color:", text_color=MUTED).pack(side="left", padx=(0, 6))
        self.bg_var = ctk.StringVar(value="auto-detect")
        ctk.CTkOptionMenu(
            opts, variable=self.bg_var, values=["auto-detect", *BG_PRESETS],
            width=140, corner_radius=8, fg_color=ACCENT, button_color=ACCENT_HOVER,
            command=lambda _v: self._schedule_preview(),
        ).pack(side="left")

        # Before / after preview
        prev = ctk.CTkFrame(self, corner_radius=12, fg_color=CARD_BG)
        prev.pack(fill="x", padx=4, pady=(0, 8))
        row = ctk.CTkFrame(prev, fg_color="transparent")
        row.pack(padx=16, pady=12)
        self.before_img = self._preview_box(row, "Before")
        ctk.CTkLabel(row, text="→", font=ctk.CTkFont(size=24), text_color=MUTED).pack(side="left", padx=14)
        self.after_img = self._preview_box(row, "After (live preview)")

        self.progress = ctk.CTkProgressBar(self, corner_radius=6, progress_color=ACCENT)
        self.progress.pack(fill="x", padx=8, pady=(4, 0))
        self.progress.set(0)
        self.status = ctk.CTkLabel(self, text="Ready", text_color=MUTED)
        self.status.pack(anchor="w", padx=8, pady=(4, 4))

        btn_frame = ctk.CTkFrame(self, fg_color="transparent")
        btn_frame.pack(fill="x", padx=4)
        self.remove_btn = ctk.CTkButton(
            btn_frame, text="✂  Remove Background",
            font=ctk.CTkFont(size=14, weight="bold"), height=44,
            corner_radius=10, fg_color=ACCENT, hover_color=ACCENT_HOVER,
            command=self.start_remove,
        )
        self.remove_btn.pack(side="left", padx=(0, 8))
        self.batch_btn = ctk.CTkButton(
            btn_frame, text="📁  Batch Process Folder", height=44,
            corner_radius=10, fg_color=("gray78", "gray28"), hover_color=("gray68", "gray35"),
            command=self.start_batch,
        )
        self.batch_btn.pack(side="left")

    def _preview_box(self, parent, title):
        box = ctk.CTkFrame(parent, fg_color="transparent")
        box.pack(side="left")
        ctk.CTkLabel(box, text=title, font=ctk.CTkFont(size=11), text_color=MUTED).pack(anchor="w")
        lbl = ctk.CTkLabel(box, text="No image", width=200, height=150, corner_radius=8,
                           fg_color=("gray85", "gray22"), text_color=MUTED)
        lbl.pack()
        return lbl

    def _on_tolerance(self, v):
        self.tol_label.configure(text=str(int(v)))
        self._schedule_preview()

    def _schedule_preview(self):
        """Redraws the "after" preview shortly after the last change (cheap: it works on a thumbnail)."""
        if self.source is None:
            return
        if self._preview_job:
            self.after_cancel(self._preview_job)
        self._preview_job = self.after(120, self._update_preview)

    def _update_preview(self):
        self._preview_job = None
        small = self.source.copy()
        small.thumbnail((400, 300))
        out = remove_background(small, int(self.tolerance_slider.get()), self._get_bg_color(self.source))
        self.after_img.configure(image=image_preview(out, (200, 150)), text="")

    def _get_bg_color(self, img=None):
        preset = BG_PRESETS.get(self.bg_var.get())
        if preset or img is None:
            return preset
        return detect_bg_color(img)  # from the full image, so the preview and the result match

    def browse(self):
        path = filedialog.askopenfilename(filetypes=IMAGE_TYPES)
        if path:
            self.load(path)

    def load(self, path):
        from PIL import Image
        try:
            self.source = Image.open(path)
            self.source.load()
        except Exception as e:
            messagebox.showerror("Can't open image", short_error(e))
            return
        self.input_path = path
        self.file_label.delete(0, "end")
        self.file_label.insert(0, path)
        self.before_img.configure(image=image_preview(self.source.convert("RGBA"), (200, 150)), text="")
        self._update_preview()

    def start_remove(self):
        if not self.input_path:
            messagebox.showwarning("No image", "Select an image first.")
            return
        self.remove_btn.configure(state="disabled")
        self.progress.set(0.3)
        self.status.configure(text="Removing background...")
        threading.Thread(target=self._remove_worker, daemon=True).start()

    def _remove_worker(self):
        try:
            output = remove_background(self.source, int(self.tolerance_slider.get()), self._get_bg_color(self.source))
            self.after(0, self.progress.set, 0.9)
            dl_dir = Path(self.config["download_dir"])
            dl_dir.mkdir(parents=True, exist_ok=True)
            out_path = unique_path(dl_dir / f"{Path(self.input_path).stem}_no_bg.png")
            output.save(out_path)
            result = (f"Saved: {out_path.name} (transparent PNG)", False)
        except Exception as e:
            result = (f"Error: {short_error(e)}", True)
        self.after(0, lambda: self._finish(*result))

    def _finish(self, msg, error=False):
        self.status.configure(text=msg, text_color=ERROR_COLOR if error else SUCCESS_COLOR)
        self.after(6000, lambda: self.status.configure(text_color=MUTED))
        self.remove_btn.configure(state="normal")
        self.batch_btn.configure(state="normal")
        self.progress.set(0)

    def start_batch(self):
        folder = filedialog.askdirectory(title="Select folder with images")
        if not folder:
            return
        exts = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tiff")
        images = sorted(f for f in Path(folder).iterdir() if f.suffix.lower() in exts)
        if not images:
            messagebox.showinfo("No images", "No images found in selected folder.")
            return
        self.batch_btn.configure(state="disabled")
        self.status.configure(text=f"Processing 0/{len(images)}...")
        threading.Thread(target=self._batch_worker, args=(images,), daemon=True).start()

    def _batch_worker(self, images):
        from PIL import Image

        dl_dir = Path(self.config["download_dir"]) / "bg_removed"
        dl_dir.mkdir(parents=True, exist_ok=True)
        tol = int(self.tolerance_slider.get())
        failed = 0
        for i, img_path in enumerate(images, 1):
            text = f"Processing {i}/{len(images)}: {img_path.name}"
            self.after(0, lambda t=text: self.status.configure(text=t))
            try:
                with Image.open(img_path) as inp:
                    out = remove_background(inp, tol, self._get_bg_color(inp))
                out.save(unique_path(dl_dir / f"{img_path.stem}_no_bg.png"))
            except Exception:
                failed += 1
            self.after(0, self.progress.set, i / len(images))
        msg = f"Done: {len(images) - failed}/{len(images)} images saved to {dl_dir.name}"
        self.after(0, lambda: self._finish(msg, failed > 0))


# ---------------------------------------------------------------------------
# IMAGE TOOLS TAB
# ---------------------------------------------------------------------------
class ImageToolsTab(ctk.CTkFrame):
    def __init__(self, master, config):
        super().__init__(master, fg_color="transparent")
        self.config = config
        self.input_files = []
        self._build_ui()

    def _build_ui(self):
        ctk.CTkLabel(
            self, text="Image Tools", font=ctk.CTkFont(size=24, weight="bold")
        ).pack(pady=(10, 2), anchor="w", padx=4)
        ctk.CTkLabel(
            self, text="Resize, compress, convert, and watermark images",
            font=ctk.CTkFont(size=12), text_color=MUTED,
        ).pack(anchor="w", padx=8, pady=(0, 16))

        # File selection card
        file_card = ctk.CTkFrame(self, corner_radius=12, fg_color=CARD_BG)
        file_card.pack(fill="x", padx=4, pady=(0, 8))
        file_inner = ctk.CTkFrame(file_card, fg_color="transparent")
        file_inner.pack(fill="x", padx=16, pady=12)
        self.file_label = ctk.CTkLabel(file_inner, text="No files selected", text_color=MUTED)
        self.file_label.pack(side="left", padx=(0, 12))
        ctk.CTkButton(
            file_inner, text="🖼  Select Images", width=130, corner_radius=8,
            fg_color=ACCENT, hover_color=ACCENT_HOVER, command=self.browse,
        ).pack(side="left", padx=(0, 8))
        ctk.CTkButton(
            file_inner, text="📁  Select Folder", width=130, corner_radius=8,
            fg_color=("gray78", "gray28"), hover_color=("gray68", "gray35"),
            command=self.browse_folder,
        ).pack(side="left")

        # Scrollable tools area
        tools = ctk.CTkScrollableFrame(self, fg_color="transparent")
        tools.pack(fill="both", padx=0, expand=True)

        def _tool_card(parent, title, icon):
            card = ctk.CTkFrame(parent, corner_radius=10, fg_color=CARD_BG)
            card.pack(fill="x", padx=4, pady=4)
            ctk.CTkLabel(
                card, text=f"  {icon}  {title}", font=ctk.CTkFont(size=13, weight="bold"),
            ).pack(anchor="w", padx=12, pady=(10, 6))
            inner = ctk.CTkFrame(card, fg_color="transparent")
            inner.pack(fill="x", padx=12, pady=(0, 10))
            return inner

        # Resize
        r = _tool_card(tools, "Resize", "↔")
        ctk.CTkLabel(r, text="W:", text_color=MUTED).pack(side="left")
        self.width_entry = ctk.CTkEntry(r, width=70, placeholder_text="auto", corner_radius=6)
        self.width_entry.pack(side="left", padx=(4, 10))
        ctk.CTkLabel(r, text="H:", text_color=MUTED).pack(side="left")
        self.height_entry = ctk.CTkEntry(r, width=70, placeholder_text="auto", corner_radius=6)
        self.height_entry.pack(side="left", padx=(4, 12))
        ctk.CTkButton(r, text="Resize", width=80, corner_radius=8, fg_color=ACCENT, hover_color=ACCENT_HOVER, command=self.do_resize).pack(side="left")

        # Compress
        c = _tool_card(tools, "Compress", "📦")
        ctk.CTkLabel(c, text="Quality:", text_color=MUTED).pack(side="left")
        self.quality_slider = ctk.CTkSlider(c, from_=10, to=100, width=180, button_color=ACCENT, progress_color=ACCENT)
        self.quality_slider.set(75)
        self.quality_slider.pack(side="left", padx=(8, 4))
        self.quality_label = ctk.CTkLabel(c, text="75%", font=ctk.CTkFont(weight="bold"))
        self.quality_label.pack(side="left", padx=(0, 12))
        self.quality_slider.configure(command=lambda v: self.quality_label.configure(text=f"{int(v)}%"))
        ctk.CTkButton(c, text="Compress", width=90, corner_radius=8, fg_color=ACCENT, hover_color=ACCENT_HOVER, command=self.do_compress).pack(side="left")

        # Convert
        cv = _tool_card(tools, "Convert Format", "🔄")
        ctk.CTkLabel(cv, text="To:", text_color=MUTED).pack(side="left")
        self.conv_fmt = ctk.StringVar(value="PNG")
        ctk.CTkOptionMenu(cv, variable=self.conv_fmt, values=["PNG", "JPEG", "WEBP", "BMP", "ICO"], width=100, corner_radius=8, fg_color=ACCENT, button_color=ACCENT_HOVER).pack(side="left", padx=(8, 12))
        ctk.CTkButton(cv, text="Convert", width=80, corner_radius=8, fg_color=ACCENT, hover_color=ACCENT_HOVER, command=self.do_convert).pack(side="left")

        # Watermark
        w = _tool_card(tools, "Watermark", "💧")
        ctk.CTkLabel(w, text="Text:", text_color=MUTED).pack(side="left")
        self.wm_entry = ctk.CTkEntry(w, width=150, placeholder_text="Your watermark", corner_radius=6)
        self.wm_entry.pack(side="left", padx=(4, 10))
        ctk.CTkLabel(w, text="Opacity:", text_color=MUTED).pack(side="left")
        self.wm_opacity = ctk.CTkSlider(w, from_=10, to=100, width=100, button_color=ACCENT, progress_color=ACCENT)
        self.wm_opacity.set(50)
        self.wm_opacity.pack(side="left", padx=(4, 12))
        ctk.CTkButton(w, text="Watermark", width=90, corner_radius=8, fg_color=ACCENT, hover_color=ACCENT_HOVER, command=self.do_watermark).pack(side="left")

        # Progress & status
        self.progress = ctk.CTkProgressBar(self, corner_radius=6, progress_color=ACCENT)
        self.progress.pack(fill="x", padx=8, pady=(8, 0))
        self.progress.set(0)
        self.status = ctk.CTkLabel(self, text="Ready", text_color=MUTED)
        self.status.pack(anchor="w", padx=8, pady=(4, 4))

    def browse(self):
        files = filedialog.askopenfilenames(
            filetypes=[("Images", "*.png *.jpg *.jpeg *.webp *.bmp *.tiff *.gif")]
        )
        if files:
            self.input_files = list(files)
            self.file_label.configure(text=f"{len(files)} file(s) selected")

    def browse_folder(self):
        folder = filedialog.askdirectory()
        if folder:
            exts = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tiff", ".gif")
            self.input_files = [
                str(f) for f in Path(folder).iterdir() if f.suffix.lower() in exts
            ]
            self.file_label.configure(text=f"{len(self.input_files)} file(s) found")

    def _out_dir(self, sub):
        d = Path(self.config["download_dir"]) / sub
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _set_buttons_state(self, state):
        def _recurse(widget):
            for child in widget.winfo_children():
                if isinstance(child, ctk.CTkButton):
                    child.configure(state=state)
                _recurse(child)
        _recurse(self)

    def _finish_tool(self, msg, error=False):
        self.status.configure(text=msg)
        self._set_buttons_state("normal")
        if not error:
            self.input_files = []
            self.file_label.configure(text="No files selected")
        self.progress.set(0)

    def do_resize(self):
        if not self.input_files:
            messagebox.showwarning("No files", "Select images first.")
            return
        self._set_buttons_state("disabled")
        self.status.configure(text="Resizing...")
        self.progress.set(0)

        def worker():
            try:
                from PIL import Image
                out = self._out_dir("resized")
                w_str = self.width_entry.get().strip()
                h_str = self.height_entry.get().strip()
                total = len(self.input_files)
                for i, f in enumerate(self.input_files, 1):
                    img = Image.open(f)
                    nw, nh = fit_size(*img.size, w_str or None, h_str or None)
                    img = img.resize((nw, nh), Image.LANCZOS)
                    img.save(out / Path(f).name)
                    self.after(0, self.progress.set, i / total)
                self.after(0, self._finish_tool, f"Done! Resized {total} images → {out}")
            except Exception as e:
                self.after(0, self._finish_tool, f"Error: {short_error(e)}", True)

        threading.Thread(target=worker, daemon=True).start()

    def do_compress(self):
        if not self.input_files:
            messagebox.showwarning("No files", "Select images first.")
            return
        self._set_buttons_state("disabled")
        self.status.configure(text="Compressing...")
        self.progress.set(0)

        def worker():
            try:
                from PIL import Image
                out = self._out_dir("compressed")
                q = int(self.quality_slider.get())
                total = len(self.input_files)
                saved = 0
                for i, f in enumerate(self.input_files, 1):
                    img = Image.open(f)
                    before = os.path.getsize(f)
                    keep = Path(f).suffix.lower() in (".jpg", ".jpeg", ".webp")
                    # PNG/BMP ignore "quality", so those are saved as JPEG to actually shrink them.
                    dest = out / (Path(f).name if keep else Path(f).stem + ".jpg")
                    if img.mode in ("RGBA", "P", "LA"):
                        img = img.convert("RGB")
                    img.save(dest, quality=q, optimize=True)
                    saved += before - os.path.getsize(dest)
                    self.after(0, self.progress.set, i / total)
                self.after(0, self._finish_tool, f"Done! Compressed {total} images at {q}% - saved {human_size(saved)}")
            except Exception as e:
                self.after(0, self._finish_tool, f"Error: {short_error(e)}", True)

        threading.Thread(target=worker, daemon=True).start()

    def do_convert(self):
        if not self.input_files:
            messagebox.showwarning("No files", "Select images first.")
            return
        self._set_buttons_state("disabled")
        self.status.configure(text="Converting...")
        self.progress.set(0)

        def worker():
            try:
                from PIL import Image
                fmt = self.conv_fmt.get()
                ext_map = {"PNG": ".png", "JPEG": ".jpg", "WEBP": ".webp", "BMP": ".bmp", "ICO": ".ico"}
                out = self._out_dir("converted")
                total = len(self.input_files)
                for i, f in enumerate(self.input_files, 1):
                    img = Image.open(f)
                    if fmt == "JPEG" and img.mode == "RGBA":
                        img = img.convert("RGB")
                    if fmt == "ICO":
                        img.save(out / (Path(f).stem + ext_map[fmt]), sizes=[(256, 256)])
                    else:
                        img.save(out / (Path(f).stem + ext_map[fmt]))
                    self.after(0, self.progress.set, i / total)
                self.after(0, self._finish_tool, f"Done! Converted {total} images to {fmt}")
            except Exception as e:
                self.after(0, self._finish_tool, f"Error: {short_error(e)}", True)

        threading.Thread(target=worker, daemon=True).start()

    def do_watermark(self):
        if not self.input_files:
            messagebox.showwarning("No files", "Select images first.")
            return
        text = self.wm_entry.get().strip()
        if not text:
            messagebox.showwarning("No text", "Enter watermark text.")
            return
        self._set_buttons_state("disabled")
        self.status.configure(text="Adding watermark...")
        self.progress.set(0)

        def worker():
            try:
                from PIL import Image, ImageDraw, ImageFont
                out = self._out_dir("watermarked")
                opacity = int(self.wm_opacity.get() * 255 / 100)
                total = len(self.input_files)
                for i, f in enumerate(self.input_files, 1):
                    img = Image.open(f).convert("RGBA")
                    overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
                    draw = ImageDraw.Draw(overlay)
                    font_size = max(20, img.width // 20)
                    try:
                        font = ImageFont.truetype("arial.ttf", font_size)
                    except Exception:
                        font = ImageFont.load_default()
                    bbox = draw.textbbox((0, 0), text, font=font)
                    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
                    x = img.width - tw - 20
                    y = img.height - th - 20
                    draw.text((x, y), text, font=font, fill=(255, 255, 255, opacity))
                    result = Image.alpha_composite(img, overlay)
                    result.convert("RGB").save(out / Path(f).name)
                    self.after(0, self.progress.set, i / total)
                self.after(0, self._finish_tool, f"Done! Watermarked {total} images")
            except Exception as e:
                self.after(0, self._finish_tool, f"Error: {short_error(e)}", True)

        threading.Thread(target=worker, daemon=True).start()


# ---------------------------------------------------------------------------
# CONVERTER TAB
# ---------------------------------------------------------------------------
class ConverterTab(ctk.CTkFrame):
    def __init__(self, master, config):
        super().__init__(master, fg_color="transparent")
        self.config = config
        self.input_path = None
        self._build_ui()

    def _build_ui(self):
        ctk.CTkLabel(
            self, text="Video Converter", font=ctk.CTkFont(size=24, weight="bold")
        ).pack(pady=(10, 2), anchor="w", padx=4)
        ctk.CTkLabel(
            self, text="Convert videos between formats using ffmpeg",
            font=ctk.CTkFont(size=12), text_color=MUTED,
        ).pack(anchor="w", padx=8, pady=(0, 16))

        if not has_ffmpeg():
            ctk.CTkLabel(
                self, text="⚠  ffmpeg not found. Run install.bat to set it up.",
                text_color=ERROR_COLOR, font=ctk.CTkFont(size=13),
            ).pack(anchor="w", padx=8, pady=10)

        # Source card
        src_card = ctk.CTkFrame(self, corner_radius=12, fg_color=CARD_BG)
        src_card.pack(fill="x", padx=4, pady=(0, 8))
        ctk.CTkLabel(src_card, text="📁  Source Video", font=ctk.CTkFont(size=13, weight="bold")).pack(anchor="w", padx=16, pady=(12, 6))
        file_inner = ctk.CTkFrame(src_card, fg_color="transparent")
        file_inner.pack(fill="x", padx=16, pady=(0, 12))
        self.file_entry = ctk.CTkEntry(file_inner, placeholder_text="Select a video file...", height=38, corner_radius=8)
        self.file_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        ctk.CTkButton(file_inner, text="Browse", width=100, corner_radius=8, fg_color=("gray78", "gray28"), hover_color=("gray68", "gray35"), command=self.browse).pack(side="left")

        # Options card
        opts_card = ctk.CTkFrame(self, corner_radius=12, fg_color=CARD_BG)
        opts_card.pack(fill="x", padx=4, pady=(0, 8))
        ctk.CTkLabel(opts_card, text="⚙  Options", font=ctk.CTkFont(size=13, weight="bold")).pack(anchor="w", padx=16, pady=(12, 6))
        opts = ctk.CTkFrame(opts_card, fg_color="transparent")
        opts.pack(fill="x", padx=16, pady=(0, 12))
        ctk.CTkLabel(opts, text="Format:", text_color=MUTED).pack(side="left", padx=(0, 6))
        self.fmt_var = ctk.StringVar(value="mp4")
        ctk.CTkOptionMenu(opts, variable=self.fmt_var, values=["mp4", "mkv", "avi", "webm", "mov", "gif"], width=110, corner_radius=8, fg_color=ACCENT, button_color=ACCENT_HOVER).pack(side="left", padx=(0, 20))
        ctk.CTkLabel(opts, text="Resolution:", text_color=MUTED).pack(side="left", padx=(0, 6))
        self.res_var = ctk.StringVar(value="original")
        ctk.CTkOptionMenu(opts, variable=self.res_var, values=["original", "1920x1080", "1280x720", "854x480", "640x360"], width=140, corner_radius=8, fg_color=ACCENT, button_color=ACCENT_HOVER).pack(side="left")

        # Progress & status
        self.progress = ctk.CTkProgressBar(self, corner_radius=6, progress_color=ACCENT)
        self.progress.pack(fill="x", padx=8, pady=(8, 0))
        self.progress.set(0)
        self.status = ctk.CTkLabel(self, text="Ready", text_color=MUTED)
        self.status.pack(anchor="w", padx=8, pady=(4, 8))

        self.convert_btn = ctk.CTkButton(
            self, text="⇄  Convert", font=ctk.CTkFont(size=15, weight="bold"),
            height=42, corner_radius=10, fg_color=ACCENT, hover_color=ACCENT_HOVER,
            command=self.start_convert,
        )
        self.convert_btn.pack(anchor="w", padx=8)

    def browse(self):
        path = filedialog.askopenfilename(
            filetypes=[("Video", "*.mp4 *.mkv *.avi *.webm *.mov *.flv *.wmv *.gif")]
        )
        if path:
            self.input_path = path
            self.file_entry.delete(0, "end")
            self.file_entry.insert(0, path)

    def start_convert(self):
        if not self.input_path:
            messagebox.showwarning("No file", "Select a video first.")
            return
        if not has_ffmpeg():
            messagebox.showerror("ffmpeg missing", "Install ffmpeg first (run install.bat).")
            return
        self.convert_btn.configure(state="disabled")
        self.progress.set(0)
        self.status.configure(text="Converting...")
        threading.Thread(target=self._convert_worker, daemon=True).start()

    def _convert_worker(self):
        try:
            dl_dir = Path(self.config["download_dir"])
            dl_dir.mkdir(parents=True, exist_ok=True)
            fmt = self.fmt_var.get()
            out = unique_path(dl_dir / f"{Path(self.input_path).stem}_converted.{fmt}")
            cmd = convert_command(ffmpeg_exe(), self.input_path, out, fmt, self.res_var.get())
            run_ffmpeg(cmd, lambda pct: self.after(0, self._show_progress, pct))
            result = (f"Done: {out.name}", False)
        except subprocess.CalledProcessError as e:
            result = (f"Error: {short_error(e)}", True)
        except Exception as e:
            result = (f"Error: {short_error(e)}", True)
        self.after(0, lambda: self._finish_convert(*result))

    def _show_progress(self, pct):
        self.progress.set(pct)
        self.status.configure(text=f"Converting... {pct * 100:.0f}%")

    def _finish_convert(self, msg, error=False):
        self.status.configure(text=msg, text_color=ERROR_COLOR if error else SUCCESS_COLOR)
        self.after(6000, lambda: self.status.configure(text_color=MUTED))
        self.convert_btn.configure(state="normal")
        if not error:
            self.file_entry.delete(0, "end")
            self.input_path = None
        self.progress.set(0)


# ---------------------------------------------------------------------------
# QR CODE TAB
# ---------------------------------------------------------------------------
class QRTab(ctk.CTkFrame):
    COLORS = {"black": "#000000", "dark blue": "#1e3a8a", "dark green": "#166534", "dark red": "#991b1b", "purple": "#5b21b6"}

    def __init__(self, master, config):
        super().__init__(master, fg_color="transparent")
        self.config = config
        self._preview_job = None
        self._build_ui()

    def _build_ui(self):
        ctk.CTkLabel(
            self, text="QR Code Generator", font=ctk.CTkFont(size=24, weight="bold")
        ).pack(pady=(10, 2), anchor="w", padx=4)
        ctk.CTkLabel(
            self, text="QR codes for links, text, Wi-Fi, email, phone and SMS, with a live preview",
            font=ctk.CTkFont(size=12), text_color=MUTED,
        ).pack(anchor="w", padx=8, pady=(0, 16))

        body = ctk.CTkFrame(self, fg_color="transparent")
        body.pack(fill="both", expand=True)
        body.grid_columnconfigure(0, weight=1)
        left = ctk.CTkFrame(body, fg_color="transparent")
        left.grid(row=0, column=0, sticky="nsew")
        right = ctk.CTkFrame(body, corner_radius=12, fg_color=CARD_BG)
        right.grid(row=0, column=1, sticky="n", padx=(8, 4))

        # Content card
        content_card = ctk.CTkFrame(left, corner_radius=12, fg_color=CARD_BG)
        content_card.pack(fill="x", padx=4, pady=(0, 8))
        ctk.CTkLabel(content_card, text="📝  Content", font=ctk.CTkFont(size=13, weight="bold")).pack(anchor="w", padx=16, pady=(12, 6))
        self.text_input = ctk.CTkTextbox(content_card, height=90, corner_radius=8)
        self.text_input.pack(fill="x", padx=16, pady=(0, 12))
        self.text_input.bind("<KeyRelease>", lambda _e: self._schedule_preview())

        # Quick templates card
        tmpl_card = ctk.CTkFrame(left, corner_radius=12, fg_color=CARD_BG)
        tmpl_card.pack(fill="x", padx=4, pady=(0, 8))
        ctk.CTkLabel(tmpl_card, text="⚡  Quick Templates", font=ctk.CTkFont(size=13, weight="bold")).pack(anchor="w", padx=16, pady=(12, 6))
        tmpl_frame = ctk.CTkFrame(tmpl_card, fg_color="transparent")
        tmpl_frame.pack(fill="x", padx=16, pady=(0, 8))
        templates = [
            ("📶  Wi-Fi", self._show_wifi),
            ("✉  Email", lambda: self.set_text("mailto:name@example.com?subject=Hello")),
            ("📞  Phone", lambda: self.set_text("tel:+212600000000")),
            ("💬  SMS", lambda: self.set_text("sms:+212600000000?body=Hello")),
        ]
        for name, cmd in templates:
            ctk.CTkButton(
                tmpl_frame, text=name, width=90, height=32, corner_radius=8,
                fg_color=("gray78", "gray28"), hover_color=("gray68", "gray35"), command=cmd,
            ).pack(side="left", padx=(0, 6))

        # Wi-Fi form (shown by the Wi-Fi template): builds the escaped WIFI: text for you
        self.wifi = ctk.CTkFrame(tmpl_card, fg_color="transparent")
        self.ssid = ctk.CTkEntry(self.wifi, width=150, placeholder_text="Network name")
        self.ssid.pack(side="left", padx=(0, 6))
        self.wpass = ctk.CTkEntry(self.wifi, width=150, placeholder_text="Password", show="•")
        self.wpass.pack(side="left", padx=(0, 6))
        self.wsec = ctk.StringVar(value="WPA")
        ctk.CTkOptionMenu(self.wifi, variable=self.wsec, values=["WPA", "WEP"], width=80, corner_radius=8,
                          fg_color=ACCENT, button_color=ACCENT_HOVER, command=lambda _v: self._wifi_changed()).pack(side="left")
        for e in (self.ssid, self.wpass):
            e.bind("<KeyRelease>", lambda _e: self._wifi_changed())

        # Options card
        opts_card = ctk.CTkFrame(left, corner_radius=12, fg_color=CARD_BG)
        opts_card.pack(fill="x", padx=4, pady=(0, 8))
        ctk.CTkLabel(opts_card, text="⚙  Options", font=ctk.CTkFont(size=13, weight="bold")).pack(anchor="w", padx=16, pady=(12, 6))
        opts = ctk.CTkFrame(opts_card, fg_color="transparent")
        opts.pack(fill="x", padx=16, pady=(0, 12))
        ctk.CTkLabel(opts, text="Size:", text_color=MUTED).pack(side="left", padx=(0, 6))
        self.size_var = ctk.StringVar(value="10")
        ctk.CTkOptionMenu(opts, variable=self.size_var, values=["5", "8", "10", "15", "20"], width=80, corner_radius=8, fg_color=ACCENT, button_color=ACCENT_HOVER).pack(side="left", padx=(0, 20))
        ctk.CTkLabel(opts, text="Color:", text_color=MUTED).pack(side="left", padx=(0, 6))
        self.color_var = ctk.StringVar(value="black")
        ctk.CTkOptionMenu(opts, variable=self.color_var, values=list(self.COLORS), width=120, corner_radius=8, fg_color=ACCENT, button_color=ACCENT_HOVER,
                          command=lambda _v: self._schedule_preview()).pack(side="left")

        self.gen_btn = ctk.CTkButton(
            left, text="▣  Save as PNG", font=ctk.CTkFont(size=15, weight="bold"),
            height=42, corner_radius=10, fg_color=ACCENT, hover_color=ACCENT_HOVER,
            command=self.generate,
        )
        self.gen_btn.pack(anchor="w", padx=8, pady=(4, 8))
        self.status = ctk.CTkLabel(left, text="", text_color=MUTED)
        self.status.pack(anchor="w", padx=8, pady=(0, 4))

        # Live preview
        ctk.CTkLabel(right, text="Preview", font=ctk.CTkFont(size=13, weight="bold")).pack(anchor="w", padx=16, pady=(12, 6))
        self.preview = ctk.CTkLabel(right, text="Type something\nto see the code", width=200, height=200,
                                    corner_radius=8, fg_color=("gray85", "gray22"), text_color=MUTED)
        self.preview.pack(padx=16, pady=(0, 16))

    def set_text(self, text):
        self.wifi.pack_forget()
        self.text_input.delete("1.0", "end")
        self.text_input.insert("1.0", text)
        self._schedule_preview()

    def _show_wifi(self):
        self.wifi.pack(anchor="w", padx=16, pady=(0, 12))
        self.ssid.focus_set()
        self._wifi_changed()

    def _wifi_changed(self):
        ssid = self.ssid.get().strip()
        self.text_input.delete("1.0", "end")
        if ssid:
            self.text_input.insert("1.0", wifi_qr_text(ssid, self.wpass.get(), self.wsec.get()))
        self._schedule_preview()

    def _schedule_preview(self):
        if self._preview_job:
            self.after_cancel(self._preview_job)
        self._preview_job = self.after(150, self._update_preview)

    def _update_preview(self):
        self._preview_job = None
        text = self.text_input.get("1.0", "end").strip()
        if not text:
            self.preview.configure(image=None, text="Type something\nto see the code")
            return
        img = make_qr(text, 8, self.COLORS[self.color_var.get()])
        self.preview.configure(image=image_preview(img, (200, 200)), text="")

    def generate(self):
        text = self.text_input.get("1.0", "end").strip()
        if not text:
            messagebox.showwarning("Empty", "Enter some content first.")
            return
        try:
            img = make_qr(text, self.size_var.get(), self.COLORS[self.color_var.get()])
            dl_dir = Path(self.config["download_dir"])
            dl_dir.mkdir(parents=True, exist_ok=True)
            out = unique_path(dl_dir / f"qr_{datetime.now():%Y%m%d_%H%M%S}.png")
            img.save(out)
            self.status.configure(text=f"Saved: {out.name} ({img.size[0]}×{img.size[1]} px)", text_color=SUCCESS_COLOR)
        except Exception as e:
            self.status.configure(text=f"Error: {short_error(e)}", text_color=ERROR_COLOR)
        self.after(6000, lambda: self.status.configure(text_color=MUTED))


# ---------------------------------------------------------------------------
# SETTINGS TAB
# ---------------------------------------------------------------------------
class SettingsTab(ctk.CTkFrame):

    def __init__(self, master, config, app):
        super().__init__(master, fg_color="transparent")
        self.config = config
        self.app = app
        self._build_ui()

    def _build_ui(self):
        # Scrollable body, so every card and the Save button stay reachable on short screens.
        body = ctk.CTkScrollableFrame(self, fg_color="transparent")
        body.pack(fill="both", expand=True)
        ctk.CTkLabel(
            body, text="Settings", font=ctk.CTkFont(size=24, weight="bold")
        ).pack(pady=(10, 2), anchor="w", padx=4)

        # Download folder card
        dl_card = ctk.CTkFrame(body, corner_radius=12, fg_color=CARD_BG)
        dl_card.pack(fill="x", padx=4, pady=(16, 8))
        ctk.CTkLabel(dl_card, text="📁  Download Folder", font=ctk.CTkFont(size=13, weight="bold")).pack(anchor="w", padx=16, pady=(12, 6))
        dl_inner = ctk.CTkFrame(dl_card, fg_color="transparent")
        dl_inner.pack(fill="x", padx=16, pady=(0, 12))
        self.dl_entry = ctk.CTkEntry(dl_inner, height=36, corner_radius=8)
        self.dl_entry.insert(0, self.config["download_dir"])
        self.dl_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        ctk.CTkButton(dl_inner, text="Browse", width=80, corner_radius=8, fg_color=("gray78", "gray28"), hover_color=("gray68", "gray35"), command=self.browse_dl).pack(side="left")

        # Theme card
        theme_card = ctk.CTkFrame(body, corner_radius=12, fg_color=CARD_BG)
        theme_card.pack(fill="x", padx=4, pady=(0, 8))
        ctk.CTkLabel(theme_card, text="🎨  Appearance", font=ctk.CTkFont(size=13, weight="bold")).pack(anchor="w", padx=16, pady=(12, 6))
        theme_inner = ctk.CTkFrame(theme_card, fg_color="transparent")
        theme_inner.pack(fill="x", padx=16, pady=(0, 12))
        self.theme_var = ctk.StringVar(value=self.config.get("theme", "dark"))
        ctk.CTkOptionMenu(theme_inner, variable=self.theme_var, values=["dark", "light", "system"], width=130, corner_radius=8, fg_color=ACCENT, button_color=ACCENT_HOVER, command=self.change_theme).pack(side="left")

        # System status card
        status_card = ctk.CTkFrame(body, corner_radius=12, fg_color=CARD_BG)
        status_card.pack(fill="x", padx=4, pady=(0, 8))
        ctk.CTkLabel(status_card, text="🔧  System Status", font=ctk.CTkFont(size=13, weight="bold")).pack(anchor="w", padx=16, pady=(12, 6))
        status_inner = ctk.CTkFrame(status_card, fg_color="transparent")
        status_inner.pack(fill="x", padx=16, pady=(0, 12))

        ff_ok = has_ffmpeg()
        ctk.CTkLabel(status_inner, text=f"●  ffmpeg: {'Installed' if ff_ok else 'Not found'}", text_color=SUCCESS_COLOR if ff_ok else ERROR_COLOR).pack(anchor="w", pady=1)
        aria_ok = has_aria2c()
        ctk.CTkLabel(status_inner, text=f"●  aria2c: {'Installed' if aria_ok else 'Not found (optional)'}", text_color=SUCCESS_COLOR if aria_ok else "#F39C12").pack(anchor="w", pady=1)
        self.aria_var = ctk.BooleanVar(value=bool(self.config.get("use_aria2c")))
        ctk.CTkCheckBox(status_inner, text="Use aria2c for downloads (faster on some sites, slower on YouTube)",
                        variable=self.aria_var, fg_color=ACCENT, hover_color=ACCENT_HOVER,
                        state="normal" if aria_ok else "disabled").pack(anchor="w", pady=(6, 1))
        try:
            import yt_dlp
            ytdlp_ver = yt_dlp.version.__version__
        except Exception:
            ytdlp_ver = "not installed"
        ctk.CTkLabel(status_inner, text=f"●  yt-dlp: {ytdlp_ver}", text_color=SUCCESS_COLOR if ytdlp_ver != "not installed" else ERROR_COLOR).pack(anchor="w", pady=1)

        # History card
        hist_card = ctk.CTkFrame(body, corner_radius=12, fg_color=CARD_BG)
        hist_card.pack(fill="both", padx=4, pady=(0, 8), expand=True)
        head = ctk.CTkFrame(hist_card, fg_color="transparent")
        head.pack(fill="x", padx=16, pady=(12, 6))
        ctk.CTkLabel(head, text="📜  Download History", font=ctk.CTkFont(size=13, weight="bold")).pack(side="left")
        ctk.CTkButton(head, text="Clear", width=70, height=28, corner_radius=8,
                      fg_color=("gray78", "gray28"), hover_color=("gray68", "gray35"),
                      command=self.clear_history).pack(side="right")
        self.history_text = ctk.CTkTextbox(hist_card, height=140, corner_radius=8)
        self.history_text.pack(fill="both", padx=16, pady=(0, 12), expand=True)
        self.on_show()

        ctk.CTkButton(
            body, text="💾  Save Settings", font=ctk.CTkFont(size=14, weight="bold"),
            height=42, corner_radius=10, fg_color=ACCENT, hover_color=ACCENT_HOVER,
            command=self.save,
        ).pack(anchor="w", padx=8, pady=(8, 4))

    def on_show(self):
        """Refreshes the history, so downloads made since the app started are listed."""
        self.history_text.configure(state="normal")
        self.history_text.delete("1.0", "end")
        history = self.config.get("history", [])
        for item in history[:30]:
            date = item.get("date", "?")[:16].replace("T", "  ")
            self.history_text.insert("end", f"{date}   {item.get('title', '?')}\n")
        if not history:
            self.history_text.insert("end", "No downloads yet.")
        self.history_text.configure(state="disabled")

    def clear_history(self):
        if self.config.get("history") and messagebox.askyesno("Clear history", "Remove the list of downloaded titles? Downloaded files are kept."):
            self.config["history"] = []
            save_config(self.config)
            self.on_show()

    def browse_dl(self):
        path = filedialog.askdirectory()
        if path:
            self.dl_entry.delete(0, "end")
            self.dl_entry.insert(0, path)

    def change_theme(self, value):
        ctk.set_appearance_mode(value)

    def save(self):
        self.config["download_dir"] = self.dl_entry.get().strip()
        self.config["theme"] = self.theme_var.get()
        self.config["use_aria2c"] = self.aria_var.get()
        save_config(self.config)
        messagebox.showinfo("Saved", "Settings saved!")


def work_area(window):
    """Usable screen size (without the taskbar) in the units CustomTkinter's geometry() expects."""
    scale = window._get_window_scaling()
    try:
        import ctypes
        from ctypes import wintypes
        r = wintypes.RECT()
        ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(r), 0)  # SPI_GETWORKAREA, physical pixels
        return (r.right - r.left) / scale, (r.bottom - r.top) / scale
    except Exception:
        return window.winfo_screenwidth(), window.winfo_screenheight() * 0.92


# ---------------------------------------------------------------------------
# MAIN APP
# ---------------------------------------------------------------------------
class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.config = load_config()

        ctk.set_appearance_mode(self.config.get("theme", "dark"))
        ctk.set_default_color_theme("blue")

        self.title(f"{APP_NAME} v{VERSION}")
        # Fit the screen: at 150 % display scaling a 700-pixel-high window is taller than a 1080p laptop screen.
        sw, sh = work_area(self)
        w = min(1050, int(sw * 0.94))
        h = min(700, int(sh * 0.94))
        self.geometry(f"{w}x{h}")
        self.minsize(850, 550)

        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        self.sidebar = Sidebar(self, self.switch_frame)
        self.sidebar.grid(row=0, column=0, sticky="nsew")

        self.content = ctk.CTkFrame(self, fg_color="transparent")
        self.content.grid(row=0, column=1, sticky="nsew", padx=16, pady=16)
        self.content.grid_propagate(False)  # a tall tab must not stretch the window past the screen
        self.content.grid_columnconfigure(0, weight=1)
        self.content.grid_rowconfigure(0, weight=1)

        self.frames = {
            "downloader": DownloaderTab(self.content, self.config),
            "audio": AudioTab(self.content, self.config),
            "bg_remover": BGRemoverTab(self.content, self.config),
            "image_tools": ImageToolsTab(self.content, self.config),
            "converter": ConverterTab(self.content, self.config),
            "qr_code": QRTab(self.content, self.config),
            "settings": SettingsTab(self.content, self.config, self),
        }

        for frame in self.frames.values():
            frame.grid(row=0, column=0, sticky="nsew")

        self.sidebar.select_default()

    def switch_frame(self, name):
        frame = self.frames[name]
        if hasattr(frame, "on_show"):
            frame.on_show()
        frame.tkraise()


if __name__ == "__main__":
    app = App()
    app.mainloop()
