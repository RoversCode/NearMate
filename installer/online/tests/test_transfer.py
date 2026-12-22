"""两端共用的 HTTP 故障回放。仅测试程序可注入来源，发布入口不接受 URL 参数。"""

from dataclasses import dataclass, field
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import sys
import threading

import pytest

from installer.online.tests.check_payload import WINDOWS, compile_harness

pytestmark = pytest.mark.skipif(sys.platform not in ("win32", "darwin"), reason="native installer")
PROFILE = "universal" if WINDOWS else "macos"
IMAGE = "NearMate-v0.4.0-macos-arm64.dmg"


def record(name, data):
    return dict(name=name, bytes=len(data), sha256=hashlib.sha256(data).hexdigest())


@pytest.fixture(scope="session")
def harness(tmp_path_factory):
    return compile_harness(tmp_path_factory.mktemp("online-harness"))


@dataclass
class Origin:
    files: dict = field(default_factory=dict)
    requests: list = field(default_factory=list)
    mode: str = "ok"
    url: str = ""
    saved: list = field(default_factory=list)


@pytest.fixture
def origin(cache):
    state = Origin()
    for index, seed in enumerate((b"alpha", b"beta"), 1):
        name = f"NearMate-universal-setup-{index}.bin" if WINDOWS else f"{IMAGE}.{index:03d}"
        state.files[name] = seed * (512 * 1024 + index)
    if WINDOWS:
        state.files["NearMate-universal-setup.exe"] = b"inert test fixture"

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            name = self.path.removeprefix("/v0.4.0/")
            offset = int(self.headers.get("Range", "bytes=0-")[6:-1])
            state.requests.append((name, offset))
            if offset:
                state.saved.append((cache / (name + ".partial")).stat().st_size)
            if state.mode == "missing" or name not in state.files:
                self.send_error(404)
                return
            data = state.files[name]
            if state.mode == "damaged":
                data = bytes([data[0] ^ 1]) + data[1:]
            if state.mode == "oversized":
                data += b"extra"
            if state.mode == "ignore-range":
                offset = 0
            self.send_response(206 if offset else 200)
            if offset:
                start = 0 if state.mode == "wrong-range" else offset
                self.send_header("Content-Range", f"bytes {start}-{len(data)-1}/{len(data)}")
            self.send_header("Content-Length", str(len(data) - offset))
            self.end_headers()
            end = 500000 if state.mode == "disconnect" and len(state.requests) == 1 else None
            try:
                self.wfile.write(data[offset:end])
            except (ConnectionResetError, BrokenPipeError, ConnectionAbortedError):
                pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        state.url = f"http://127.0.0.1:{server.server_port}/v0.4.0/"
        thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        try:
            yield state
        finally:
            server.shutdown()
            thread.join()


@pytest.fixture
def cache(tmp_path):
    return tmp_path / "带 空格" / "cache"


@pytest.fixture
def invoke(harness, tmp_path, cache, origin):
    data = {"version": "0.4.0", PROFILE: [record(k, v) for k, v in origin.files.items()]}
    if not WINDOWS:
        data.update(image=record(IMAGE, b"".join(origin.files.values())), minimum="26.2")
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps(data))

    def run(*, local="-", expected=0, cancel=0):
        completed = subprocess.run([harness, manifest, PROFILE, origin.url, cache, local, str(cancel)],
                                   capture_output=True, text=True, encoding="utf-8-sig", timeout=30)
        assert completed.returncode == expected, completed.stdout + completed.stderr
        if expected:
            assert not (cache / data.get("image", {"name": "NearMate-universal-setup.exe"})["name"]).exists()
            return
        prepared = Path(completed.stdout.strip().splitlines()[-1])
        assert prepared.is_relative_to(cache)
        if WINDOWS:
            assert prepared.name == "NearMate-universal-setup.exe"
            for name, content in origin.files.items():
                assert (prepared.parent / name).read_bytes() == content
        else:
            assert prepared.name == IMAGE
            assert prepared.read_bytes() == b"".join(origin.files.values())
        return prepared
    return run


def test_cache_reuse_then_corrupt_cache_repair(invoke, origin):
    result = invoke()
    assert [name for name, _ in origin.requests] == list(origin.files)
    origin.requests.clear()
    invoke()
    assert origin.requests == []
    result.write_bytes(b"x" * result.stat().st_size)
    invoke()
    assert origin.requests


@pytest.mark.parametrize("mode", ["ok", "ignore-range", "wrong-range"])
def test_cancel_and_resume(invoke, origin, mode):
    invoke(cancel=131072, expected=2)
    assert len(origin.requests) == 1
    origin.mode = mode
    invoke(expected=1 if mode == "wrong-range" else 0)
    assert 0 < origin.requests[1][1] < len(next(iter(origin.files.values())))
    if mode == "wrong-range":
        origin.mode = "ok"
        invoke()


def test_connection_lost_retries_only_remaining_bytes(invoke, origin):
    origin.mode = "disconnect"
    invoke()
    # 断开时套接字缓冲区的尾部可能尚未落盘。请求必须从实际保存处续传。
    assert 0 < origin.requests[1][1] == origin.saved[0] <= 500000


@pytest.mark.parametrize("mode", ["damaged", "oversized", "missing"])
def test_broken_response_never_opens(invoke, origin, mode):
    origin.mode = mode
    invoke(expected=1)
    origin.mode = "ok"
    invoke()


def test_local_source_is_verified_without_network(invoke, origin, tmp_path):
    directory = tmp_path / "下载"
    directory.mkdir()
    invoke(expected=1, local=directory)
    for name, content in origin.files.items():
        (directory / name).write_bytes(content)
    first = directory / next(iter(origin.files))
    first.write_bytes(b"?" * first.stat().st_size)
    invoke(expected=1, local=directory)
    first.write_bytes(origin.files[first.name])
    invoke(local=directory)
    assert not origin.requests


@pytest.mark.skipif(WINDOWS, reason="Windows 链接策略随系统配置而异")
def test_cache_symlink_rejected_without_writing(invoke, cache, tmp_path, origin):
    elsewhere = tmp_path / "other"
    elsewhere.mkdir()
    cache.parent.mkdir(parents=True)
    cache.symlink_to(elsewhere, target_is_directory=True)
    invoke(expected=1)
    assert not origin.requests and not list(elsewhere.iterdir())


@pytest.mark.skipif(not WINDOWS, reason="仅适用于 Windows 安装目录")
def test_windows_reparse_and_unrelated_files(invoke, cache, tmp_path, origin):
    original = tmp_path / "original"
    original.mkdir()
    cache.parent.mkdir(parents=True)
    subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(cache), str(original)],
                   check=True, capture_output=True)
    try:
        invoke(expected=1)
        assert not list(original.iterdir())
    finally:
        cache.rmdir()
    cache.mkdir()
    (cache / "unexpected.dll").write_bytes(b"leave intact")
    invoke(expected=1)
    assert (cache / "unexpected.dll").read_bytes() == b"leave intact"
    assert not origin.requests


def test_linked_partial_never_overwrites_other_data(invoke, cache, origin, tmp_path):
    cache.mkdir(parents=True)
    other = tmp_path / "personal"
    other.write_bytes(b"important")
    (cache / (next(iter(origin.files)) + ".partial")).hardlink_to(other)
    invoke(expected=1)
    assert other.read_bytes() == b"important"
    assert not origin.requests


def test_bad_partial_does_not_become_usable(invoke, cache, origin):
    cache.mkdir(parents=True)
    partial = cache / (next(iter(origin.files)) + ".partial")
    partial.write_bytes(b"corruption")
    invoke(expected=1)
    assert origin.requests[0][1] == len(b"corruption")
    invoke()
    assert origin.requests[1][1] == 0


def test_wrong_local_folder_does_not_erase_online_progress(invoke, cache, origin, tmp_path):
    invoke(cancel=131072, expected=2)
    name = next(iter(origin.files))
    partial = cache / (name + ".partial")
    old = partial.read_bytes()
    wrong = tmp_path / "incomplete"
    wrong.mkdir()
    (wrong / name).write_bytes(b"x" * len(origin.files[name]))
    invoke(local=wrong, expected=1)
    assert old and partial.read_bytes() == old
    invoke()
    assert origin.requests[1][1] == len(old)


@pytest.mark.skipif(not WINDOWS, reason="验证 Windows 安装文件交接")
def test_windows_existing_models_and_local_core_only(tmp_path, cache, harness, origin):
    local = tmp_path / "本地程序"
    local.mkdir()
    program = "NearMate-universal-runtime.exe"
    core_data = b"test, do not execute"
    (local / program).write_bytes(core_data)
    installed = tmp_path / "models"
    installed.mkdir()
    pin = b"correct model"
    (installed / "asr.onnx").write_bytes(pin)
    file = record("model-test.bin", pin)
    file.update(url="https://invalid.example/not-accessed", target="asr.onnx")
    manifest = tmp_path / "components.json"
    manifest.write_text(json.dumps(dict(
        version="0.4.0", components={"universal": record(program, core_data)}, models=[file]
    )))
    subprocess.run([harness, manifest, PROFILE, origin.url, cache, local, "0", "models", installed],
                   timeout=15, check=True)
    assert not origin.requests
    assert (cache / program).read_bytes() == core_data
    assert (cache / file["name"]).read_bytes() == (installed / "asr.onnx").read_bytes() == pin
    assert not (cache / file["name"]).samefile(installed / "asr.onnx")
