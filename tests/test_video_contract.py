import io
import uuid

import pytest

from scripts.video_upload import send_file


def test_tus_resume():
    calls = []

    def request(url, method, headers, body):
        calls.append((method, headers, body))
        assert "Authorization" not in headers
        return 200 if method == "HEAD" else 204, {
            "upload-offset": "7" if method == "HEAD" else "16"
        }

    send_file(
        io.BytesIO(b"0123456789abcdef"),
        16,
        "https://eu-uploader-1.kinescope.io/v2/upload/" + str(uuid.uuid4()),
        request,
    )
    assert calls[-1][2] == b"789abcdef"


def test_forbidden_redirect():
    url = "https://eu-uploader-1.kinescope.io/v2/upload/" + str(uuid.uuid4())
    for candidate in (
        url,
        url.replace("kinescope.io", "kinescope.io.test"),
        url.replace("https", "http"),
    ):
        with pytest.raises(ValueError):
            send_file(
                io.BytesIO(),
                16,
                candidate,
                lambda *a: (307, {"location": "https://other.invalid"}),
            )
