import os, shutil, sys
from pathlib import Path

print("=" * 50)
print("  MediaToolkit - Full System Test")
print("=" * 50)

# Step 1: Fix PATH to find winget-installed tools
pkgs = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Packages"
if pkgs.exists():
    for exe in pkgs.rglob("*.exe"):
        if exe.name.lower() in ("deno.exe", "aria2c.exe", "ffmpeg.exe", "ffprobe.exe"):
            d = str(exe.parent)
            if d not in os.environ["PATH"]:
                os.environ["PATH"] = d + os.pathsep + os.environ["PATH"]

print("\n[1] Checking tools...")
deno = shutil.which("deno")
aria2c = shutil.which("aria2c")
ffmpeg = shutil.which("ffmpeg")
print(f"  deno:   {'OK' if deno else 'MISSING'} - {deno or ''}")
print(f"  aria2c: {'OK' if aria2c else 'MISSING'} - {aria2c or ''}")
print(f"  ffmpeg: {'OK' if ffmpeg else 'MISSING'} - {ffmpeg or ''}")

print("\n[2] Checking Python packages...")
try:
    import customtkinter; print(f"  customtkinter: OK ({customtkinter.__version__})")
except: print("  customtkinter: MISSING")
try:
    import yt_dlp; print(f"  yt-dlp: OK ({yt_dlp.version.__version__})")
except: print("  yt-dlp: MISSING")
try:
    from PIL import Image; print(f"  Pillow: OK")
except: print("  Pillow: MISSING")
try:
    import qrcode; print(f"  qrcode: OK")
except: print("  qrcode: MISSING")

print("\n[3] Testing actual YouTube download...")
dl_dir = str(Path.home() / "Downloads" / "MediaToolkit")
os.makedirs(dl_dir, exist_ok=True)

opts = {
    "outtmpl": os.path.join(dl_dir, "%(title)s.%(ext)s"),
    "format": "bv*+ba/b" if ffmpeg else "b",
    "noplaylist": True,
    "quiet": False,
    "no_warnings": False,
    "socket_timeout": 15,
    "concurrent_fragment_downloads": 8,
}

if ffmpeg:
    opts["ffmpeg_location"] = str(Path(ffmpeg).parent)

if aria2c:
    opts["external_downloader"] = "aria2c"
    opts["external_downloader_args"] = {
        "default": [
            "--max-connection-per-server=16",
            "--split=16",
            "--file-allocation=none",
            "--console-log-level=warn",
        ]
    }

try:
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.download(["https://www.youtube.com/watch?v=jNQXAC9IVRw"])
    print(f"\n  SUCCESS! Check: {dl_dir}")
    for f in Path(dl_dir).iterdir():
        print(f"  File: {f.name} ({f.stat().st_size / 1024:.0f} KB)")
except Exception as e:
    print(f"\n  FAILED: {e}")

print("\n" + "=" * 50)
print("  Test complete!")
print("=" * 50)
