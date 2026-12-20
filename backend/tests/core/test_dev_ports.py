from __future__ import annotations

import socket
import sys

import pytest

from companion.core.app import LOCAL_DEV_ORIGINS
from companion.core.dev_ports import ensure_port_available, load_dev_ports


def test_shared_dev_ports_and_cors_origins() -> None:
    """共享端口契约同时驱动 Backend 默认端点和两个开发前端来源。"""

    ports = load_dev_ports()
    assert ports["backend"].port == 8765
    assert "http://127.0.0.1:5173" in LOCAL_DEV_ORIGINS
    assert "http://127.0.0.1:5174" in LOCAL_DEV_ORIGINS
    assert "http://127.0.0.1:5175" not in LOCAL_DEV_ORIGINS


def test_ensure_port_available_rejects_existing_listener() -> None:
    """服务启动前的 bind 预检应拒绝已经被监听的端口。"""

    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    port = listener.getsockname()[1]
    try:
        with pytest.raises(OSError):
            ensure_port_available("127.0.0.1", port)
    finally:
        listener.close()


@pytest.mark.skipif(sys.platform != "darwin", reason="验证 macOS 的 TCP 快速重启")
@pytest.mark.parametrize("host, family", [("127.0.0.1", socket.AF_INET), ("::1", socket.AF_INET6)])
def test_mac_restart_accepts_time_wait_but_not_a_live_uvicorn_listener(host: str, family: int):
    """上一进程主动关闭连接后，端口预检应与 asyncio 实际监听使用相同的地址复用策略。"""
    with socket.socket(family, socket.SOCK_STREAM) as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind((host, 0))
        listener.listen(1)
        port = listener.getsockname()[1]
        with pytest.raises(OSError):
            ensure_port_available(host, port)
        with socket.create_connection((host, port), timeout=2) as client:
            connection, _ = listener.accept()
            connection.close()
            assert client.recv(1) == b""

    ensure_port_available(host, port)
