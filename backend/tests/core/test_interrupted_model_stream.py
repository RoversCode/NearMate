"""慢速的模型传输不可拖住被打断的回复与下一个用户请求。"""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Thread
from time import monotonic
from types import SimpleNamespace

import httpx
import pytest
from companion.llm.stream_lifecycle import iter_cancellable_stream
from companion.realtime.cancellation import (
    CancellationToken,
    CombinedCancellationSignal,
)
from openai import OpenAI


@pytest.mark.parametrize("protocol", ["HTTP/1.0", "HTTP/1.1"])
def test_cancel_during_blocked_chat_stream_does_not_wait_for_server(protocol):
    """本机 SSE 出第一句后停住。取消必须唤醒正在等下个片段的真实 HTTP 读取。"""
    ready, completed, release = Event(), Event(), Event()
    errors = []

    class DelayedStream(BaseHTTPRequestHandler):
        protocol_version = protocol

        def do_POST(self):
            self.close_connection = True
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            stalled = request["messages"][0]["content"] == "讲故事"
            text = "故事的开头。" if stalled else "接着讲。"
            payload = {
                "model": "local",
                "object": "chat.completion.chunk",
                "id": "test",
                "created": 1,
                "choices": [{"index": 0, "delta": {"content": text}, "finish_reason": None}],
            }
            chunk = ("data: " + json.dumps(payload) + "\n\n").encode()
            end = b"data: [DONE]\n\n"
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(chunk) + len(end)))
            self.end_headers()
            self.wfile.write(chunk)
            self.wfile.flush()
            if stalled:
                release.wait(10)
            try:
                self.wfile.write(end)
            except OSError:
                pass

    cancel = CancellationToken()
    with (
        ThreadingHTTPServer(("127.0.0.1", 0), DelayedStream) as server,
        OpenAI(
            base_url=f"http://127.0.0.1:{server.server_port}/v1",
            api_key="test",
            max_retries=0,
            timeout=3,
            http_client=httpx.Client(trust_env=False, limits=httpx.Limits(max_connections=1)),
        ) as client,
    ):

        def read_response():
            try:
                stream = client.chat.completions.create(
                    model="local", messages=[{"role": "user", "content": "讲故事"}], stream=True
                )
                signal = CombinedCancellationSignal(cancel, CancellationToken())
                for item in iter_cancellable_stream(stream, signal):
                    assert item.choices[0].delta.content == "故事的开头。"
                    ready.set()
            except Exception as exc:  # noqa: BLE001 - 把读取线程中的异常转交测试主线程断言。
                errors.append(exc)
            finally:
                completed.set()

        http = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        reader = Thread(target=read_response, daemon=True)
        http.start()
        reader.start()
        try:
            # 首次加载 SDK 的开销与打断响应无关。收到首句后再计时，取消回调也计入预算。
            assert ready.wait(10), errors
            assert not completed.wait(0.06)
            deadline = monotonic() + 0.6
            cancel.cancel("barge_in")
            assert completed.wait(max(0, deadline - monotonic())) and monotonic() <= deadline, (
                "取消后不能等到服务器发送下一个 token 才开始续说"
            )
            assert not errors
            # 服务端仍未放行第一轮，下一轮必须能立即取得唯一的连接池名额。
            followup = client.chat.completions.create(
                model="local", messages=[{"role": "user", "content": "继续"}], stream=True
            )
            assert [item.choices[0].delta.content for item in iter_cancellable_stream(followup, CancellationToken())] == [
                "接着讲。"
            ]
        finally:
            release.set()
            reader.join(4)
            server.shutdown()
            http.join(1)


@pytest.mark.parametrize("protocol,closed", [(b"HTTP/2", False), (b"HTTP/1.1", True)])
def test_cancel_does_not_abort_shared_or_already_released_connections(protocol, closed):
    receiving, exit_read = Event(), Event()
    probes = []
    network = SimpleNamespace(get_extra_info=lambda key: probes.append(key))
    response = httpx.Response(200, extensions={"http_version": protocol, "network_stream": network})
    response.is_closed = closed

    class Stream:
        def __iter__(self):
            receiving.set()
            exit_read.wait(1)
            yield "late"

        def close(self):
            exit_read.set()

    stream = Stream()
    stream.response = response
    signal = CancellationToken()
    seen = []
    thread = Thread(target=lambda: seen.extend(iter_cancellable_stream(stream, signal)), daemon=True)
    thread.start()
    assert receiving.wait(1)
    signal.cancel("barge_in")
    thread.join(2)
    assert not thread.is_alive() and not seen and not probes


@pytest.mark.parametrize("platform", ["darwin", "win32"])
def test_cancel_wakes_then_leaves_final_http1_close_to_the_reader(monkeypatch, platform):
    import socket
    from threading import get_ident

    monkeypatch.setattr("sys.platform", platform)
    started, awake, proceed = Event(), Event(), Event()
    close_threads = []

    class Socket(socket.socket):
        def shutdown(self, how):
            assert how == socket.SHUT_RDWR
            awake.set()

    class Stream:
        def __iter__(self):
            started.set()
            awake.wait(1)
            proceed.wait(1)
            yield "late"

        def close(self):
            close_threads.append(get_ident())

    with Socket() as sock:
        stream = Stream()
        stream.response = httpx.Response(
            200,
            extensions={
                "http_version": b"HTTP/1.1",
                "network_stream": SimpleNamespace(get_extra_info=lambda _: sock),
            },
        )
        stream.response.is_closed = False
        signal = CancellationToken()
        seen = []
        reader = Thread(target=lambda: seen.extend(iter_cancellable_stream(stream, signal)), daemon=True)
        reader.start()
        try:
            assert started.wait(1)
            signal.cancel("barge_in")
            assert awake.is_set() and not close_threads
            assert (sock.fileno() == -1) == (platform == "win32")
        finally:
            proceed.set()
            reader.join(2)
        assert not reader.is_alive() and not seen
        assert close_threads == [reader.ident]
