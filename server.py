#!/usr/bin/env python3
"""YouTube to MP4/MP3 converter backend. Requires yt-dlp and ffmpeg."""

import hashlib, json, os, re, shutil, subprocess, sys, threading, time, uuid
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlparse, parse_qs

PORT = int(os.environ.get("PORT", 8080))
DOWNLOADS = Path(os.environ.get("DOWNLOAD_DIR", "/tmp/ytconvert"))
MAX_DURATION = 4 * 3600  # 4 hours
CLEANUP_AGE = 600  # delete files older than 10 minutes

DOWNLOADS.mkdir(parents=True, exist_ok=True)

# ---------- helpers ----------

YT_RE = re.compile(
    r"(?:https?://)?(?:www\.|m\.|music\.)?(?:youtube\.com/(?:watch\?.*v=|shorts/|embed/|live/)|youtu\.be/)([\w-]{11})"
)

def extract_video_id(url: str) -> str | None:
    m = YT_RE.search(url)
    return m.group(1) if m else None

def safe_filename(name: str, max_len: int = 120) -> str:
    BAD = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
    n = BAD.sub("_", name).strip().rstrip(". ")
    return n[:max_len].rstrip(". ") or "video"

def run_ytdlp(*args, timeout=60):
    r = subprocess.run(
        [sys.executable, "-m", "yt_dlp", *args],
        capture_output=True, text=True, timeout=timeout
    )
    return r

def get_info(url: str) -> dict:
    r = run_ytdlp(
        "--dump-json", "--no-playlist", "--no-download",
        "--no-warnings", "--skip-download", url, timeout=30
    )
    if r.returncode != 0:
        err = r.stderr.strip().split("\n")[-1] if r.stderr.strip() else "Unknown error"
        raise ValueError(err)
    return json.loads(r.stdout)

def download(url: str, fmt: str, job_id: str):
    """Download and convert. fmt is 'mp4', '1080', '720', or 'mp3'."""
    job_dir = DOWNLOADS / job_id
    job_dir.mkdir(exist_ok=True)
    status_file = job_dir / "status.json"

    def write_status(**kw):
        status_file.write_text(json.dumps(kw))

    write_status(state="downloading", progress=0)

    try:
        is_mp3 = fmt == "mp3"
        ext = "mp3" if is_mp3 else "mp4"
        out_template = str(job_dir / f"%(title)s [%(id)s].{ext}")

        if is_mp3:
            args = [
                "--no-playlist", "--no-warnings",
                "-x", "--audio-format", "mp3", "--audio-quality", "0",
                "--embed-thumbnail", "--add-metadata",
                "-o", out_template, url
            ]
        else:
            height = {"1080": "1080", "720": "720"}.get(fmt, "")
            if height:
                fmt_str = f"bestvideo[height<={height}][ext=mp4]+bestaudio[ext=m4a]/bestvideo[height<={height}]+bestaudio/best[height<={height}]"
            else:
                fmt_str = "bestvideo[ext=mp4]+bestaudio[ext=m4a]/bestvideo+bestaudio/best"
            args = [
                "--no-playlist", "--no-warnings",
                "-f", fmt_str,
                "--merge-output-format", "mp4",
                "--embed-thumbnail", "--add-metadata",
                "-o", out_template, url
            ]

        write_status(state="converting", progress=30)

        r = run_ytdlp(*args, timeout=600)

        if r.returncode != 0:
            err = r.stderr.strip().split("\n")[-1] if r.stderr.strip() else "Download failed"
            write_status(state="error", error=err)
            return

        # find the output file
        out_file = None
        for f in job_dir.iterdir():
            if f.suffix in (".mp4", ".mp3", ".m4a", ".webm", ".mkv"):
                out_file = f
                break

        if not out_file:
            write_status(state="error", error="No output file produced")
            return

        write_status(
            state="done", progress=100,
            filename=out_file.name,
            size=out_file.stat().st_size
        )

    except subprocess.TimeoutExpired:
        write_status(state="error", error="Download timed out (10 minute limit)")
    except Exception as e:
        write_status(state="error", error=str(e))


# ---------- cleanup thread ----------

def cleanup_loop():
    while True:
        time.sleep(60)
        try:
            now = time.time()
            for d in DOWNLOADS.iterdir():
                if d.is_dir() and (now - d.stat().st_mtime) > CLEANUP_AGE:
                    shutil.rmtree(d, ignore_errors=True)
        except Exception:
            pass

threading.Thread(target=cleanup_loop, daemon=True).start()


# ---------- HTTP handler ----------

class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass  # quiet

    def _json(self, code, data):
        body = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", len(body))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def _cors(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_OPTIONS(self):
        self._cors()

    def do_GET(self):
        path = self.path.split("?")[0]

        if path == "/" or path == "/index.html":
            html = (Path(__file__).parent / "index.html").read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", len(html))
            self.end_headers()
            self.wfile.write(html)
            return

        if path.startswith("/api/status/"):
            job_id = path.split("/")[-1]
            status_file = DOWNLOADS / job_id / "status.json"
            if not status_file.exists():
                self._json(404, {"error": "Job not found"})
                return
            self._json(200, json.loads(status_file.read_text()))
            return

        if path.startswith("/api/download/"):
            job_id = path.split("/")[-1]
            status_file = DOWNLOADS / job_id / "status.json"
            if not status_file.exists():
                self._json(404, {"error": "Job not found"})
                return
            status = json.loads(status_file.read_text())
            if status.get("state") != "done":
                self._json(400, {"error": "Not ready"})
                return
            filepath = DOWNLOADS / job_id / status["filename"]
            if not filepath.exists():
                self._json(404, {"error": "File not found"})
                return
            size = filepath.stat().st_size
            self.send_response(200)
            ct = "audio/mpeg" if filepath.suffix == ".mp3" else "video/mp4"
            self.send_header("Content-Type", ct)
            self.send_header("Content-Length", size)
            self.send_header("Content-Disposition", f'attachment; filename="{filepath.name}"')
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            with open(filepath, "rb") as f:
                while chunk := f.read(1 << 20):
                    self.wfile.write(chunk)
            return

        self.send_error(404)

    def do_POST(self):
        path = self.path.split("?")[0]
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length)) if length else {}

        if path == "/api/info":
            url = body.get("url", "").strip()
            if not url:
                self._json(400, {"error": "No URL provided"})
                return
            vid = extract_video_id(url)
            if not vid:
                self._json(400, {"error": "That doesn't look like a YouTube link. Paste a youtube.com or youtu.be URL."})
                return
            try:
                info = get_info(url)
            except ValueError as e:
                self._json(400, {"error": str(e)})
                return
            except Exception as e:
                self._json(500, {"error": f"Failed to get video info: {e}"})
                return
            duration = info.get("duration") or 0
            if duration > MAX_DURATION:
                self._json(400, {"error": f"Video is too long ({duration // 3600}h). Max is {MAX_DURATION // 3600} hours."})
                return
            self._json(200, {
                "id": info.get("id"),
                "title": info.get("title", ""),
                "duration": duration,
                "thumbnail": info.get("thumbnail", ""),
                "uploader": info.get("uploader", ""),
                "view_count": info.get("view_count"),
                "width": info.get("width"),
                "height": info.get("height"),
            })
            return

        if path == "/api/convert":
            url = body.get("url", "").strip()
            fmt = body.get("format", "mp4")
            if fmt not in ("mp4", "1080", "720", "mp3"):
                self._json(400, {"error": "Invalid format"})
                return
            vid = extract_video_id(url)
            if not vid:
                self._json(400, {"error": "Invalid YouTube URL"})
                return
            job_id = uuid.uuid4().hex[:12]
            threading.Thread(target=download, args=(url, fmt, job_id), daemon=True).start()
            self._json(200, {"job_id": job_id})
            return

        self.send_error(404)


if __name__ == "__main__":
    # check dependencies
    if not shutil.which("ffmpeg"):
        print("ERROR: ffmpeg not found. Install it first.")
        sys.exit(1)
    try:
        run_ytdlp("--version", timeout=10)
    except Exception:
        print("ERROR: yt-dlp not found. Install with: pip install yt-dlp")
        sys.exit(1)

    print(f"Starting server on http://0.0.0.0:{PORT}")
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
