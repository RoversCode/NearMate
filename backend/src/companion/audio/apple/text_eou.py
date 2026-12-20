"""在支持 Arm SME 的 Mac 上为固定版本的 FireRedChat 替换整数矩阵乘法。"""

from __future__ import annotations

import hashlib
import mmap
import platform
import subprocess
from pathlib import Path

from .onnx_graph import model_type
from .weights import _fields

# 对应 installer/realtime-assets.json 的两份原始图。自定义模型一律交给原始执行器。
_DIGESTS = {
    "chinese_best_model_q8.onnx": "e0738b2d2f8cf17ee75fc8ac8a36f2b0a9dcb29f288387df4ab7554f0c3f6317",
    "multilingual_best_model_q8.onnx": "285cafedb0263b065d83964ecc728b795bb281688b0d6525f6c7ca6cb1f756df",
}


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

    from companion.core.runtime_paths import NATIVE_ROOT

    operator = NATIVE_ROOT / "libnearmate_turn.dylib"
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
    options = ort.SessionOptions()
    options.intra_op_num_threads = 4
    options.inter_op_num_threads = 1
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    options.add_session_config_entry(
        "session.model_external_initializers_file_folder_path", str(path.parent.resolve())
    )
    options.register_custom_ops_library(str(operator))
    session = ort.InferenceSession(
        _sme_graph(path), sess_options=options, providers=["CPUExecutionProvider"]
    )
    session.disable_fallback()
    return session
