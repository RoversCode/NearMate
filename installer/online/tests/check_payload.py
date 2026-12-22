"""在本机回环端口用真实发布分卷测中断、续传和缓存复用，不执行安装。"""

import argparse
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading

BASE = Path(__file__).resolve().parents[1]
WINDOWS = sys.platform == "win32"


def compile_harness(work):
    if WINDOWS:
        binary = work / "test.exe"
        compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        subprocess.run([compiler, "/nologo", "/codepage:65001", "/warnaserror+", "/optimize+", "/platform:x64",
                        "/r:System.Web.Extensions.dll", f"/out:{binary}", BASE / "windows/Transfer.cs",
                        BASE / "tests/Harness.cs"], check=True)
    else:
        binary = work / "test"
        subprocess.run(["swiftc", "-O", "-warnings-as-errors", "-parse-as-library", "-o", binary,
                        BASE / "macos/Transfer.swift", BASE / "tests/Harness.swift"], check=True)
    return binary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("profile", choices=["universal", "cuda"] if WINDOWS else ["macos"])
    parser.add_argument("work", type=Path)
    parser.add_argument("--models", action="store_true", help="本地提供程序组件，从正式魔搭仓库下载固定模型")
    parser.add_argument("--installed-models", type=Path, help="校验复用已有 ckpt，原件必须保持不变")
    parser.add_argument("--switch-from", type=Path, help="用另一种 Windows 配置下载的缓存检查切换过程")
    args = parser.parse_args()
    manifest = args.output / "manifest.json"
    release = json.loads(manifest.read_text())
    assets = {row["name"]: row for row in release[args.profile]}
    if args.models:
        core = release["components"][args.profile] if WINDOWS else release["core"]
        assets = {core["name"]: core}
    prefix = "/v" + release["version"] + "/"
    work = args.work.resolve()
    work.mkdir(parents=True, exist_ok=False)
    harness = compile_harness(work)
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            name = self.path.removeprefix(prefix)
            if name not in assets:
                self.send_error(404)
                return
            item = assets[name]
            offset = int(self.headers.get("Range", "bytes=0-")[6:-1])
            requests.append(dict(name=name, offset=offset))
            self.send_response(206 if offset else 200)
            if offset:
                self.send_header("Content-Range", f"bytes {offset}-{item['bytes']-1}/{item['bytes']}")
            self.send_header("Content-Length", str(item["bytes"] - offset))
            self.end_headers()
            try:
                with (args.output / "assets" / name).open("rb") as file:
                    file.seek(offset)
                    while chunk := file.read(1024 * 1024):
                        self.wfile.write(chunk)
            except (ConnectionResetError, BrokenPipeError, ConnectionAbortedError):
                pass

    cache = work / "download"
    preserved = {}
    if args.switch_from:
        assert WINDOWS and args.models and not args.installed_models
        other = "universal" if args.profile == "cuda" else "cuda"
        cache.mkdir()
        for item in [release["components"][other], *release["models"]]:
            name = item["name"]
            copied = cache / name
            shutil.copyfile(args.switch_from / name, copied)
            preserved[name] = (copied.stat().st_ino, copied.stat().st_mtime_ns)
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}{prefix}"
            cmd = [harness, manifest, args.profile, url, cache, "-"]
            mode = ["models"] if args.models else []
            if args.installed_models:
                assert args.models
                mode.append(args.installed_models)
            stopped = subprocess.run([*cmd, "33554432", *mode], timeout=120)
            assert stopped.returncode == 2 and len(requests) == 1
            completed = subprocess.run([*cmd, "0", *mode], timeout=1800, check=True,
                                       stdout=subprocess.PIPE, encoding="utf-8-sig")
            reused = sum(line.startswith("reuse ") for line in completed.stdout.splitlines())
            assert reused == (len(release["models"]) if args.installed_models else 0)
            assert len(requests) == len(assets) + 1 and requests[1]["offset"] >= 33554432
            assert [r["name"] for r in requests[1:]] == list(assets)
            subprocess.run([*cmd, "0", *mode], timeout=240, check=True)
            assert len(requests) == len(assets) + 1
        finally:
            server.shutdown()
            thread.join()
    expected = release[args.profile] if WINDOWS else [release["image"]]
    if args.models:
        expected = [core] + release["models"]
        if not WINDOWS:
            app = cache / "安装 NearMate/NearMate.app"
            subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", app], check=True)
    for file in expected:
        result = cache / file["name"]
        if args.models and not WINDOWS:
            result = app / "Contents/Resources/runtime/backend/ckpt" / file["target"] if file.get("target") else (
                args.output / "assets" / file["name"]
            )
        assert result.stat().st_size == file["bytes"]
        with result.open("rb") as stream:
            assert hashlib.file_digest(stream, "sha256").hexdigest() == file["sha256"]
        if args.installed_models and "target" in file:
            with (args.installed_models / file["target"]).open("rb") as stream:
                assert hashlib.file_digest(stream, "sha256").hexdigest() == file["sha256"]
    for name, stamp in preserved.items():
        preserved_file = cache / name
        assert stamp == (preserved_file.stat().st_ino, preserved_file.stat().st_mtime_ns)
    evidence = dict(profile=args.profile, requests=requests, cached_requests=0, reused_models=reused,
                    unchanged_cache_files=len(preserved),
                    verified_bytes=sum(item["bytes"] for item in expected))
    (work / "verified.json").write_text(json.dumps(evidence, indent=2))
    print(json.dumps(evidence))


if __name__ == "__main__":
    main()
