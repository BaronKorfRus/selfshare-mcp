"""One isolated job at a time. No network, application data volume or credentials."""
import functools
import http.server
import io
import os
from pathlib import Path
import socketserver
import subprocess
import tarfile
import tempfile
import threading
from urllib.parse import quote

from PIL import Image, ImageOps

Image.MAX_IMAGE_PIXELS = 25_000_000


class Static(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def end_headers(self):
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; font-src 'self' data:; base-uri 'none'")
        super().end_headers()


def run(*command):
    subprocess.run(command, timeout=14, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def screenshot(root, main, out):
    handler = functools.partial(Static, directory=str(root))
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            run("chromium-headless-shell", "--no-sandbox", "--disable-gpu",
                "--disable-dev-shm-usage",
                "--user-data-dir=" + str(out.parent / "profile"), "--hide-scrollbars",
                "--window-size=1200,630", "--virtual-time-budget=1500",
                "--screenshot=" + str(out), f"http://127.0.0.1:{server.server_port}/" + quote(main))
        finally:
            server.shutdown()


def render(root, main):
    path = root / main
    out = root.parent / "page.png"
    ext = path.suffix.lower()
    if ext in (".html", ".htm"):
        for name in ("cover.webp", "cover.png", "cover.jpg", "cover.jpeg"):
            candidate = path.parent / name
            if candidate.is_file():
                path = candidate
                break
        else:
            screenshot(root, main, out)
            path = out
    elif ext == ".pdf":
        run("pdftoppm", "-singlefile", "-scale-to", "1600", "-png", str(path), str(out.with_suffix("")))
        path = out
    with Image.open(path, formats=["PNG", "JPEG", "WEBP", "GIF"]) as src:
        src.draft("RGB", (1200, 630))
        img = ImageOps.exif_transpose(src).convert("RGBA")
    if ext == ".pdf":
        img = ImageOps.fit(img, (1200, 630), centering=(0.5, 0))
    else:
        img = ImageOps.contain(img, (1200, 630))
    canvas = Image.new("RGB", (1200, 630), "#f3f5fa")
    canvas.paste(img, ((1200-img.width)//2, (630-img.height)//2), img)
    result = io.BytesIO()
    canvas.save(result, "JPEG", quality=89)
    return result.getvalue()


class Job(socketserver.StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(10)
        try:
            with tempfile.TemporaryDirectory() as work:
                root = Path(work) / "site"
                root.mkdir()
                main = self.rfile.readline(4096).decode().rstrip("\n")
                if not (root/main).resolve().is_relative_to(root):
                    return
                with tarfile.open(fileobj=self.rfile, mode="r|") as archive:
                    for member in archive:
                        if not member.isfile():
                            return
                        archive.extract(member, root, filter="data")
                self.rfile.read()  # Drain tar padding before closing the socket.
                self.wfile.write(render(root, main))
        except Exception:
            # Inputs and error details can contain private filenames.
            return


if __name__ == "__main__":
    address = "/socket/render"
    Path(address).unlink(missing_ok=True)
    os.umask(0o077)
    with socketserver.UnixStreamServer(address, Job) as server:
        server.serve_forever()
