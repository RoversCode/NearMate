# StreamVox 的 Apple Silicon 集成包

`streamvox-3.1.2+realtime.1-cp312-none-macosx_15_0_arm64.whl` 供 macOS 15+、arm64、CPython 3.12 使用。它由本地 StreamVox 源码构建，基于 [3.1.2](https://github.com/RoversCode/StreamVox/tree/v3.1.2) 增加可选的实时推理实现、独立安装 ID 与 ModelScope 固定清单。源码和原生库许可见安装包中的 `dist-info/licenses`。应用仍使用原有 Windows 与其他平台依赖。

- SDK 的 SHA-256 为 `7e4e6ed728ba61a74d4c2b28ee40953f185156b85a6d0713e3fd12f3daa24bb4`，文件大小 2,369,913 字节。NearMate 的 `pyproject.toml` 和 `uv.lock` 固定本地相对路径及文件摘要。
- [StreamVox 24k Realtime Apple](https://www.modelscope.cn/models/ChengHee/StreamVox-24k-Realtime-Apple) 固定提交为 `d0ca3a36f040b68c265a58658bce252655b30b3f`，清单 SHA-256 为 `44f03fa38b74432855b59e3e3564560aeb942faa86f9b3de5d1034dfe3a27477`。原版继续使用 `breeze-tts-2-gguf`，两者的模型文件独立。
- wheel 不包含语音模型权重或录音。权重在用户选择后单独下载，许可见 [NearMate 第三方声明](../../../THIRD_PARTY_NOTICES.md) 和各模型目录。**Derived from Breeze TTS 2 by BreezeBlue and licensed for research and non-commercial use only.**

## 构建和核验

在包含本次实时版代码及模型清单的 StreamVox 源码目录中，使用原生 Python 3.12、项目开发依赖和已校验的 llama.cpp b8683 原生库。发布构建工具从 Git 已提交的源码导出，更新本地开发构建时也要确保导出的源码包含实时版模块和完整的 `apple-models.json`。构建工具会检查所含的 Python 文件、原生库及许可。

```sh
.venv/bin/python -m tools.build_macos_wheel --local-version realtime.1 --outdir dist/local
```

重新构建时，wheel 的封装时间和本地签名可能改变文件摘要。更新集成包时需同步固定文件名和摘要，并验证产品与 SDK 的版本约束。在 NearMate 项目根目录运行以下命令。

```sh
uv lock --check
uv sync --frozen --extra dev
.venv/bin/python -m pytest -q installer/tests/test_macos_realtime_bundle.py backend/tests/audio/test_breeze_realtime.py
```
