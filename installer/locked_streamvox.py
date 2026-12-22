"""从 uv.lock 读取 Windows 安装包要复用的 StreamVox wheel 摘要。"""

from pathlib import Path
import re
import tomllib


def windows_requirement(lock: Path) -> str:
    # 同一个包在锁文件中还包含 macOS wheel 和其它平台的源码条目。
    with lock.open("rb") as file:
        packages = tomllib.load(file)["package"]
    matches = []
    for package in packages:
        if package["name"] != "streamvox":
            continue
        version = package["version"]
        filename = f"streamvox-{version}-cp312-none-win_amd64.whl"
        url = f"https://github.com/RoversCode/StreamVox/releases/download/v{version}/{filename}"
        if package["source"].get("url") != url:
            continue
        for wheel in package.get("wheels", []):
            if wheel["url"] == url:
                matches.append((version, wheel.get("hash", "")))
    if len(matches) != 1:
        raise ValueError("uv.lock 必须包含唯一的 Windows x64 StreamVox wheel")
    version, digest = matches[0]
    if not re.fullmatch(r"\d+\.\d+\.\d+", version) or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        raise ValueError("StreamVox 版本号或 SHA256 无效")
    return f"streamvox=={version} --hash={digest}"


if __name__ == "__main__":
    print(windows_requirement(Path(__file__).resolve().parents[1] / "uv.lock"))
