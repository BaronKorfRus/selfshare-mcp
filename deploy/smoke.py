"""Exercise the built web app with temporary storage and no network."""

from tempfile import TemporaryDirectory
from pathlib import Path
from urllib.parse import urljoin
from share.store import Store
from share.web import create_app

with TemporaryDirectory() as tmp:
    root = Path(tmp)
    store = Store(root / "db", root / "storage")
    site = root / "site"
    site.mkdir()
    (site / "index.html").write_text(
        '<html><head><link rel="stylesheet" href="style.css"></head><body><img src="logo.png"></body></html>'
    )
    (site / "style.css").write_text("body{}")
    (site / "logo.png").write_bytes(b"image")
    key = store.publish(site, "Smoke").key
    client = create_app(store, base_url="https://share.example").test_client()
    for suffix in ("", "/"):
        page = client.get("/s/" + key + suffix, follow_redirects=True)
        assert page.status_code == 200 and page.request.path.endswith("/")
        assert b"/favicon.ico?v=1" in page.data
        for name, mime in [("style.css", "text/css"), ("logo.png", "image/png")]:
            asset = client.get(urljoin(page.request.path, name))
            assert asset.status_code == 200 and asset.mimetype == mime
            asset.close()
        page.close()
    assert client.get("/preview/about.jpg").data.startswith(b"\xff\xd8")
    icon = client.get("/favicon.ico")
    assert icon.status_code == 200 and icon.data.startswith(b"\x00\x00\x01\x00")
    icon.close()
    assert client.get("/robots.txt").text.splitlines()[-4:] == [
        "User-agent: *",
        "Allow: /about",
        "Allow: /preview/about.jpg",
        "Disallow: /",
    ]
