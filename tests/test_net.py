"""多连接下载器：不信任伪造的分片与未经验证的缓存。"""

from __future__ import annotations

import hashlib
import http.server
import random
import re
import threading

import pytest

from vocal2midi.core import net


class _RangeServer:
    def __init__(self, payload: bytes) -> None:
        self.payload = payload
        self.wrong = payload[:1] and bytes([payload[0] ^ 1]) + payload[1:]
        self.serve_wrong = False
        self.ignore_range = False
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_args):
                pass

            def do_HEAD(self):
                self.send_response(200)
                self.send_header("Content-Length", str(len(outer.payload)))
                self.send_header("Accept-Ranges", "bytes")
                self.end_headers()

            def do_GET(self):
                if outer.ignore_range:
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(outer.payload)))
                    self.end_headers()
                    try:
                        self.wfile.write(outer.payload)
                    except OSError:
                        pass
                    return
                match = re.match(r"bytes=(\d+)-(\d+)", self.headers.get("Range", ""))
                if not match:
                    self.send_response(400)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                start, end = map(int, match.groups())
                source = outer.wrong if outer.serve_wrong else outer.payload
                body = source[start : end + 1]
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{end}/{len(outer.payload)}")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                try:
                    self.wfile.write(body)
                except OSError:
                    pass

        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}/file.bin"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *_exc):
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)


def test_range_ignored_is_rejected_instead_of_writing_corrupt_file(tmp_path):
    payload = random.Random(11).randbytes(5 * 1024 * 1024)
    with _RangeServer(payload) as server:
        server.ignore_range = True
        dest = tmp_path / "file.bin"
        with pytest.raises(net.DownloadError, match="Range"):
            net.download(
                server.url,
                dest,
                connections=4,
                expected_sha256=hashlib.sha256(payload).hexdigest(),
            )
    assert dest.exists() is False


def test_checksum_failure_clears_bad_parts_so_retry_can_succeed(tmp_path):
    payload = random.Random(12).randbytes(5 * 1024 * 1024)
    with _RangeServer(payload) as server:
        dest = tmp_path / "file.bin"
        parts = tmp_path / "file.bin.parts"
        digest = hashlib.sha256(payload).hexdigest()
        server.serve_wrong = True
        with pytest.raises(net.DownloadError, match="sha256"):
            net.download(server.url, dest, connections=4, expected_sha256=digest)
        assert parts.exists() is False

        server.serve_wrong = False
        result = net.download(server.url, dest, connections=4, expected_sha256=digest)
        assert result.bytes_written == len(payload)
        assert hashlib.sha256(dest.read_bytes()).hexdigest() == digest


def test_cache_without_expected_digest_is_not_trusted(tmp_path):
    payload = random.Random(13).randbytes(5 * 1024 * 1024)
    with _RangeServer(payload) as server:
        dest = tmp_path / "file.bin"
        dest.write_bytes(b"stale")
        net.download(server.url, dest, connections=4)
        assert dest.read_bytes() == payload
