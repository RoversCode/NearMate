"""在支持 Arm SME 的 Mac 上为固定版本的 FireRedChat 替换整数矩阵乘法。"""

from __future__ import annotations

import hashlib
import mmap
import os
import platform
import subprocess
from pathlib import Path

from streamvox.backends.apple.onnx_graph import model_type
from streamvox.backends.apple.weights import _fields

# 对应 installer/realtime-assets.json 的两份原始图。自定义模型一律交给原始执行器。
_DIGESTS = {
    "chinese_best_model_q8.onnx": "e0738b2d2f8cf17ee75fc8ac8a36f2b0a9dcb29f288387df4ab7554f0c3f6317",
    "multilingual_best_model_q8.onnx": "285cafedb0263b065d83964ecc728b795bb281688b0d6525f6c7ca6cb1f756df",
}


# Graph metadata only. Large initializers continue to point into the original
# unmodified ONNX files, with the original ONNX Runtime path available on all Macs.
_GRAPH_DIGESTS = {
    "chinese_best_model_q8.onnx": "6ecb8ef4050a4020ef9cf0a6d32b8775c2f8aec3a6c3764a3ea56485f935cacc",
    "multilingual_best_model_q8.onnx": "ce016d30f8c418d9aa78c638b2cd3caf5e5e2afd1df43cf5177453676541f0a2",
}


def prepare_sme_graphs(directory: Path) -> None:
    """构建阶段离线生成算子图，用原始文件偏移量引用参数。"""
    for name, expected in _GRAPH_DIGESTS.items():
        model = directory / name
        data = _sme_graph(model)
        if hashlib.sha256(data).hexdigest() != expected:
            raise ValueError(f"FireRedChat SME 计算图摘要与发行版本不符：{name}")
        model.with_suffix(".sme.pb").write_bytes(data)


def load_sme_graph(path: Path) -> bytes | None:
    """已签名应用只加载预制图。完整性检查失败时使用原有 ONNX 执行器。"""
    from streamvox.assets.verified_files import cached_sha256

    if path.is_symlink() or cached_sha256(path) != _DIGESTS.get(path.name):
        return None
    graph = path.with_suffix(".sme.pb")
    if graph.is_file() and not graph.is_symlink() and graph.stat().st_size < 2 << 20:
        data = graph.read_bytes()
        if hashlib.sha256(data).hexdigest() == _GRAPH_DIGESTS.get(path.name):
            return data
    if os.environ.get("NEARMATE_PACKAGED") == "1":
        return None
    return _sme_graph(path)


def _read_initializer(tensor, data: mmap.mmap, start: int, end: int, path: Path):
    """仅保留大张量在原始模型文件中的位置和长度，避免另存权重。"""
    previous = start
    for tag, wire, value, stop in _fields(data, start, end):
        if (tag, wire) == (9, 2):  # TensorProto.raw_data
            tensor.data_location = 1
            for key, text in (
                ("location", path.name),
                ("offset", str(value)),
                ("length", str(stop - value)),
            ):
                tensor.external_data.add(key=key, value=text)
        else:
            tensor.MergeFromString(data[previous:stop])
        previous = stop


def _read_graph(graph, data: mmap.mmap, start: int, end: int, path: Path):
    previous = start
    for tag, wire, value, stop in _fields(data, start, end):
        if (tag, wire) == (5, 2) and stop - value >= 65536:
            _read_initializer(graph.initializer.add(), data, value, stop, path)
        else:
            graph.MergeFromString(data[previous:stop])
        previous = stop


def _sme_graph(path: Path) -> bytes:
    """保留量化、缩放、分词、注意力和最后的两分类输出，仅加速已核验的 72 个乘法。"""
    model = model_type()()
    with path.open("rb") as source, mmap.mmap(source.fileno(), 0, access=mmap.ACCESS_READ) as data:
        if hashlib.sha256(data).hexdigest() != _DIGESTS[path.name]:
            raise ValueError("轮次检测模型与矩阵加速实现的版本不符")
        previous = 0
        for tag, wire, value, stop in _fields(data, 0, len(data)):
            if (tag, wire) == (7, 2):
                _read_graph(model.graph, data, value, stop, path)
            else:
                model.MergeFromString(data[previous:stop])
            previous = stop

    targets = {
        tensor.name
        for tensor in model.graph.initializer
        if tensor.data_type == 2 and tuple(tensor.dims) in {(768, 768), (768, 3072), (3072, 768)}
    }
    count = 0
    for node in model.graph.node:
        if node.op_type == "MatMulInteger" and len(node.input) == 4 and node.input[1] in targets:
            node.op_type = "MacU8MatMul"
            node.domain = "com.nearmate"
            count += 1
    if count != 72:
        raise ValueError("轮次检测模型计算图不匹配")
    model.opset_import.add(domain="com.nearmate", version=1)
    return model.SerializeToString()


def create_sme_session(path: Path):
    """不支持 SME 的系统以及没有编译扩展的构建继续使用原始 ONNX 图。"""
    import onnxruntime as ort

    try:
        from nearmate_turn import LIBRARY as operator
    except ImportError:
        return None
    if (
        platform.machine() != "arm64"
        or path.name not in _DIGESTS
        or ort.__version__ != "1.21.1"
        or not operator.is_file()
    ):
        return None
    supported = subprocess.check_output(["/usr/sbin/sysctl", "-in", "hw.optional.arm.FEAT_SME"], text=True)
    if supported.strip() != "1":
        return None
    graph = load_sme_graph(path)
    if graph is None:
        return None
    options = ort.SessionOptions()
    options.intra_op_num_threads = 4
    options.inter_op_num_threads = 1
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    options.add_session_config_entry(
        "session.model_external_initializers_file_folder_path", str(path.parent.resolve())
    )
    options.register_custom_ops_library(str(operator))
    session = ort.InferenceSession(graph, sess_options=options, providers=["CPUExecutionProvider"])
    session.disable_fallback()
    return session
