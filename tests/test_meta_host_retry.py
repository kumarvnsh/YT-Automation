from unittest import mock

import requests

from src import meta_uploader


class _Resp:
    def __init__(self, code):
        self.status_code = code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} error")

    def json(self):
        return {"id": 7, "browser_download_url": "https://example.test/reel.mp4"}


def _env(name):
    return {"GITHUB_REPOSITORY": "o/r", "GITHUB_TOKEN": "t"}.get(name)


def test_host_retries_a_brief_404(tmp_path):
    f = tmp_path / "v.mp4"
    f.write_bytes(b"x")
    posts = [_Resp(404), _Resp(201)]
    with mock.patch.object(meta_uploader, "env", _env), \
         mock.patch.object(meta_uploader, "_ensure_media_release", return_value=1), \
         mock.patch.object(meta_uploader.requests, "post", side_effect=posts) as post, \
         mock.patch.object(meta_uploader.time, "sleep") as sleep:
        url, _ = meta_uploader._host_video(f)
    assert url == "https://example.test/reel.mp4"
    assert post.call_count == 2
    sleep.assert_called_once_with(10)


def test_host_gives_up_after_all_tries(tmp_path):
    f = tmp_path / "v.mp4"
    f.write_bytes(b"x")
    tries = len(meta_uploader.HOST_RETRY_WAITS) + 1
    with mock.patch.object(meta_uploader, "env", _env), \
         mock.patch.object(meta_uploader, "_ensure_media_release", return_value=1), \
         mock.patch.object(meta_uploader.requests, "post", return_value=_Resp(404)) as post, \
         mock.patch.object(meta_uploader.time, "sleep"):
        try:
            meta_uploader._host_video(f)
        except requests.HTTPError:
            pass
        else:
            raise AssertionError("expected HTTPError")
    assert post.call_count == tries


def test_host_does_not_retry_auth_errors(tmp_path):
    f = tmp_path / "v.mp4"
    f.write_bytes(b"x")
    with mock.patch.object(meta_uploader, "env", _env), \
         mock.patch.object(meta_uploader, "_ensure_media_release", return_value=1), \
         mock.patch.object(meta_uploader.requests, "post", return_value=_Resp(401)) as post, \
         mock.patch.object(meta_uploader.time, "sleep"):
        try:
            meta_uploader._host_video(f)
        except requests.HTTPError:
            pass
    assert post.call_count == 1
