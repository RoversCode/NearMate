"""Apple Silicon 推理组件。导入包时不分配 GPU 资源。"""

import os
import sys

if sys.platform == "darwin":
    # 必须在首次执行 MLX matmul 前设置。M5 上即使张量类型为 FP32，
    # MLX 的 TF32 快速路径仍会减少乘法有效位，影响声码和端点判断。
    os.environ["MLX_ENABLE_TF32"] = "0"
