import hashlib
from urllib.parse import quote

import pytest

from installer.online import models


def fixture(tmp_path):
    ckpt = tmp_path / "backend/ckpt"
    ckpt.mkdir(parents=True)
    (ckpt / "asr").mkdir()
    (ckpt / "asr/one.onnx").write_bytes(b"pin")
    revision = "a" * 40
    relative = "asr/one.onnx"
    return dict(
        path=relative, sha256=hashlib.sha256(b"pin").hexdigest(), size_bytes=3,
        urls=["https://www.modelscope.cn/api/v1/models/ChengHee/NearMate/repo?"
              f"Revision={revision}&FilePath={quote('ckpt/' + relative, safe='')}"],
    )


def test_validate_pins_and_only_externalize_the_model(tmp_path):
    row = fixture(tmp_path)
    files = models.checked_models(tmp_path, [row])
    assert files[0] == dict(name=f"model-{row['sha256']}.bin", bytes=3, sha256=row['sha256'],
                            target=row['path'], url=row['urls'][0])
    layout = models.inno_layout(files)
    assert r'Excludes: "\resources\runtime\backend\ckpt\asr\one.onnx"' in layout
    assert 'Flags: external ignoreversion' in layout
    assert 'DestName: "one.onnx"' in layout
    assert f'Hash: "{row["sha256"]}"' in layout
    assert 'PrepareToInstall' in layout and 'GetSHA256OfFile' in layout
    assert 'http' not in layout


@pytest.mark.parametrize("fault", ["hash", "size", "url", "http", "mutable", "duplicate", "escape", "inno", "empty"])
def test_reject_modified_models_or_unsafe_downloads(tmp_path, fault):
    row = fixture(tmp_path)
    if fault == "hash":
        row["sha256"] = "c" * 64
    if fault == "size":
        row["size_bytes"] = 42
    if fault == "url":
        row["urls"][0] = row["urls"][0].replace("modelscope.cn", "modelscope.cn.invalid")
    if fault == "http":
        row["urls"][0] = row["urls"][0].replace("https", "http")
    if fault == "mutable":
        row["urls"][0] = row["urls"][0].replace("a" * 40, "main")
    if fault == "escape":
        row["path"] = "asr/../asr/one.onnx"
    if fault == "inno":
        row["path"] = '{src}/other";'
    rows = [] if fault == "empty" else [row, row] if fault == "duplicate" else [row]
    with pytest.raises(ValueError):
        models.checked_models(tmp_path, rows)


def test_windows_core_cannot_mix_model_revisions(tmp_path):
    import json
    root = tmp_path / "online"
    root.mkdir()
    assets = tmp_path / "assets"
    assets.mkdir()
    model = models.checked_models(tmp_path, [fixture(tmp_path)])
    for profile in ("cuda", "universal"):
        dst = root / profile
        dst.mkdir()
        contents = profile.encode()
        name = f"NearMate-{profile}-runtime.exe"
        (dst / name).write_bytes(contents)
        layout_sha = hashlib.sha256(models.inno_layout(model).encode()).hexdigest()
        metadata = dict(models=model, runtime_sha256="a" * 64, layout_sha256=layout_sha)
        (dst / "online.json").write_text(json.dumps(metadata))
        (dst / "runtime.sha256").write_text(hashlib.sha256(contents).hexdigest())
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(models, "CATALOG", tmp_path / "pins.json")
        pin = dict(path=model[0]["target"], urls=[model[0]["url"]],
                   size_bytes=model[0]["bytes"], sha256=model[0]["sha256"])
        models.CATALOG.write_text(json.dumps(dict(assets=[pin])))
        details = models.windows_components(root, assets)
        assert details["models"] == model
        assert details["components"]["cuda"]["bytes"] == 4
        (root / "universal/NearMate-universal-runtime.exe").write_bytes(b"wrong")
        second = tmp_path / "copy"
        second.mkdir()
        with pytest.raises(ValueError):
            models.windows_components(root, second)
