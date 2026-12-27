"""从 Alicization 的固定版公开 JSON 投影中文短反应所需的特征，不执行上游代码。"""

import hashlib
import json
import sys
from pathlib import Path

COMMIT = "9318fa62d713b019d3508f521e31a0114e66feda"
SHA256 = "4c2768ee3016b497e47747c1000e5ed32131c7b6b46ad7706e5cc034c66b81c1"
LETTERS = "嗯恩唔噢哦喔哈嘿呵啊哇呀欸诶哎呃哼嚯哟嗷真的太好有意原来如此是这样道理我在听着想懂了对思厉害棒精彩友赞酷学到啦呢耶子还蛮挺也可真笑死哒哦嗨好确实哇咦那这么非常超级绝哎哟喽乐趣"
OUTPUT = Path(__file__).resolve().parents[2] / "backend/src/companion/realtime/overlap_zh.json"


def project(raw: bytes) -> dict:
    if hashlib.sha256(raw).hexdigest() != SHA256:
        raise ValueError("请核对 overlap_textclf_v3en.json 的版本")
    model = json.loads(raw)["langs"]["zh"]
    alphabet = set(LETTERS)
    weights = {}
    for feature, weight in model["weights"].items():
        kind, _, letters = feature.partition(":")
        if kind in ("LEN", "END", "NUM") or (letters and set(letters) <= alphabet):
            weights[feature] = weight
    return {
        "origin": f"kkcc-1/Alicization@{COMMIT} / overlap_textclf_v3en.json (zh subset)",
        "alphabet": "".join(sorted(alphabet)),
        "bias": model["bias"],
        "weights": weights,
    }


if __name__ == "__main__":
    data = project(Path(sys.argv[1]).read_bytes())
    OUTPUT.write_text(
        json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf8", newline="\n"
    )
