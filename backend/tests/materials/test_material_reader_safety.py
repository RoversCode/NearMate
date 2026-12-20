from pathlib import Path

from companion.filesystem.safety import (
    FileSystemNodeSnapshot,
    inspect_filesystem_node,
)
from companion.materials.readers.registry import MaterialReaderRegistry


def test_material_reader_does_not_enter_reparse_directory(
    tmp_path: Path,
    monkeypatch,
) -> None:
    """验证材料 Reader 不会把 Junction 形状的子目录当成普通目录读取。

    Args:
        tmp_path: pytest 提供的临时目录。
        monkeypatch: pytest 提供的函数替换工具。
    """

    folder = tmp_path / "bundle"
    unsafe_directory = folder / "linked-project"
    unsafe_directory.mkdir(parents=True)
    (unsafe_directory / "secret.txt").write_text("secret", encoding="utf-8")
    (folder / "visible.txt").write_text("visible", encoding="utf-8")

    def inspect_with_reparse_directory(path: Path) -> FileSystemNodeSnapshot:
        snapshot = inspect_filesystem_node(path)
        if path == unsafe_directory:
            return FileSystemNodeSnapshot(
                node_kind="directory",
                is_linked_or_reparse=True,
                size=0,
            )
        return snapshot

    monkeypatch.setattr(
        "companion.materials.readers.registry.inspect_filesystem_node",
        inspect_with_reparse_directory,
    )

    result = MaterialReaderRegistry.default().read(folder)

    assert result.local_file_count == 1
    assert [part.display_name for part in result.parts] == ["visible.txt"]
    assert result.ignored_reasons == {"missing_or_symlink": 1}


def test_macos_packages_are_not_ingested_or_enumerated_as_folder_materials(
    tmp_path: Path, monkeypatch,
) -> None:
    """Finder 将应用包和照片图库显示为单个项目，不应展开其中的子文件。"""

    import time
    from types import SimpleNamespace
    from companion.materials import type_registry
    from companion.materials.ingestion import MaterialIngestionService
    from companion.materials.preflight import _inspect_folder
    from companion.materials.recent_validation import inspect_recent_material_path

    monkeypatch.setattr(type_registry, "sys", SimpleNamespace(platform="darwin"))
    for name in ("编辑器.app", "图库.photoslibrary"):
        package = tmp_path / name
        (package / "Contents").mkdir(parents=True)
        (package / "Contents" / "internal.txt").write_text("internal", encoding="utf-8")
        attachment, reason = MaterialIngestionService().ingest_staged_material(
            {"kind": "dragged_folder", "path": str(package)},
            turn_id="turn", created_at="2026-01-01", material_id="id",
        )
        assert attachment is None and reason == "unsupported_extension"
        assert inspect_recent_material_path(package, expected_node_kind="directory") == "unsafe"
        assert not MaterialReaderRegistry.default().read(package).readable

    (tmp_path / "文件.txt").write_text("visible", encoding="utf-8")
    result = MaterialReaderRegistry.default().read(tmp_path)
    assert [part.display_name for part in result.parts] == ["文件.txt"]
    assert result.ignored_reasons == {"unsupported_extension": 2}
    assert _inspect_folder(tmp_path, deadline=time.monotonic() + 1).local_files == 1
