VIDEO TO MP4 — YouTube Converter
=================================

A simple web app that converts YouTube videos to MP4 or MP3.
Paste a link, pick a format, download the file.

WHAT YOU NEED
-------------
- A server (VPS) — DigitalOcean, Hetzner, Oracle Cloud free tier, etc.
- Python 3.10+ OR Docker

OPTION 1: RUN WITH DOCKER (easiest)
------------------------------------
1. Copy these files to your server
2. Build and run:

   docker build -t ytconvert .
   docker run -d -p 8080:8080 --name ytconvert ytconvert

3. Open http://your-server-ip:8080

To update yt-dlp later (YouTube changes things):
   docker exec ytconvert pip install -U yt-dlp
   docker restart ytconvert

OPTION 2: RUN WITH PYTHON
--------------------------
1. Install dependencies:
   sudo apt install ffmpeg
   pip install yt-dlp

2. Run:
   python server.py

3. Open http://your-server-ip:8080

CUSTOM DOMAIN
--------------
To use a domain like yourdomain.com:
1. Buy a domain (Namecheap, Porkbun, ~$10/year)
2. Point the domain's DNS to your server IP (A record)
3. Put Caddy or nginx in front as a reverse proxy for HTTPS:

   # Install Caddy, then create /etc/caddy/Caddyfile:
   yourdomain.com {
       reverse_proxy localhost:8080
   }

   # Caddy handles HTTPS certificates automatically.

ENVIRONMENT VARIABLES
----------------------
PORT          — Server port (default: 8080)
DOWNLOAD_DIR  — Temp folder for downloads (default: /tmp/ytconvert)

FILES
------
server.py   — Python backend (yt-dlp + HTTP server)
index.html  — The website frontend
Dockerfile  — For Docker deployment
