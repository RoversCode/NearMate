# 第三方组件与素材声明

NearMate 自有代码采用 Apache-2.0。根许可证不替代下列组件、模型或素材的原始权利声明。

| 组件或素材 | 来源与许可边界 |
| --- | --- |
| StreamVox 3.1.2 | [StreamVox](https://github.com/RoversCode/StreamVox/tree/v3.1.2)，自有代码为 Apache-2.0；llama.cpp 原生库保留 MIT，LLVM OpenMP 15.0.5 保留 Apache-2.0 WITH LLVM-exception；许可全文随 SDK wheel 一并分发。原生库与模型分别适用其 [第三方声明](https://github.com/RoversCode/StreamVox/blob/v3.1.2/THIRD_PARTY_NOTICES.md)。 |
| Qwen3-TTS 文本分词器 | `backend/ckpt/tokenizer.json` 原样来自 [ChengHee/qwen3-tts-clone-0.6b-gguf](https://www.modelscope.cn/models/ChengHee/qwen3-tts-clone-0.6b-gguf)，固定 revision `8ebe93d73f320eda154a893bc37b2ee8c78fde78`，上游为 [Qwen3-TTS](https://github.com/QwenLM/Qwen3-TTS)。适用 Apache-2.0，保留原 [LICENSE](installer/licenses/qwen3-tts/LICENSE.txt) 与 [NOTICE](installer/licenses/qwen3-tts/NOTICE.txt) 中的 Alibaba Cloud（Qwen Team）及转换者声明。本项目分发该文件用于文字 token 统计；对应语音模型权重仍单独下载。 |
| 实时输入模型镜像 | [NearMate ModelScope](https://www.modelscope.cn/models/ChengHee/NearMate) 仅镜像固定版本资源；各文件的原来源、许可与摘要见 [运行资产说明](installer/runtime-assets.md) 和 [实时资源清单](installer/realtime-assets.json)。模型保留各自 Apache-2.0、BSD-2-Clause 或 MIT 许可与版权声明。 |
| 中文短反应分类器 | [Project Alicization / kkcc-1](https://github.com/kkcc-1/Alicization/blob/9318fa62d713b019d3508f521e31a0114e66feda/src/alicization/turn/models/overlap_textclf_v3en.json) 的中文特征与系数子集。NearMate 去除了其他语种和适用范围以外的权重，重写推理逻辑并另设决策边界。出处和版权见 [NOTICE](NOTICE) 与[上游声明](https://github.com/kkcc-1/Alicization/blob/9318fa62d713b019d3508f521e31a0114e66feda/NOTICE)，源目录采用 Apache-2.0。 |
| 可选的本机语义检索 | [intfloat/multilingual-e5-small](https://huggingface.co/intfloat/multilingual-e5-small/tree/614241f622f53c4eeff9890bdc4f31cfecc418b3) 标注 MIT。开启后按平台单独下载分词器和权重，文件清单见 [e5_assets.py](backend/src/companion/personal_memory/e5_assets.py)。 |
| 可选的本机接话模型 | [AustinXiao / VoxTurn v1](https://huggingface.co/AustinXiao/voxturn/tree/fe3d4a319c4e74279544188bd0e8292325852dbc) 的权重与上游代码标注 [CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/)，仅供非商业使用。底座 [Qwen3-ASR-0.6B-hf](https://huggingface.co/Qwen/Qwen3-ASR-0.6B-hf/tree/7f1569a48a89f3e3f4dc3a5c9d28bddd903bc76c) 标注 Apache-2.0。NearMate 使用自行实现的 MLX 前向计算，加载时在内存合并适配器并读取中文句尾分类结果。模型文件按需另行下载。 |
| 仅用于独立评测的数据 | [LiveKit EOT Bench 语料](https://huggingface.co/datasets/livekit/eot-bench-data) 标注 CC BY 4.0，[CMRC 2018](https://github.com/ymcui/cmrc2018) 为 CC BY-SA 4.0，[LongMemEval](https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned) 标注 MIT。这些语料不随应用分发。 |
| Live2D Cubism Core 与官方样例模型 | [Live2D Cubism SDK](https://www.live2d.com/sdk/about/)，适用 Live2D 的 SDK 与样例素材条款；不标注为 NearMate 的 Apache-2.0 资产。 |
| Q 版大肥鱼（DS 鲸鱼娘）虚拟形象 | `desktop/src/renderer/public/live2d/resources/DeepSeekChibi/` 来自 [A8Chann/dsh-pet-live2d](https://github.com/A8Chann/dsh-pet-live2d/tree/2b48355bc9fb0c99cd5d32df64675b1900629e88/dsh-live2d-pet/pets/ds-whale-girl)，上游按 [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/deed.zh-hans) 分发，独立于本项目的 Apache-2.0。角色原作「溟月」：上善无形；女仆二次设计：ZipZipPipe；Q 版发布：氵六青；原视频模型署名：茶坤菜的。保留署名、非商业使用与相同方式共享条件；商业使用须另获相应权利人的授权。模型数据原样保留，动作收尾由 NearMate 代码控制。素材目录内 [NOTICE.txt](desktop/src/renderer/public/live2d/resources/DeepSeekChibi/NOTICE.txt) 记录固定来源、完整署名及上游许可转述的证据范围，并与 LICENSE、原始使用须知一同随包分发。 |
| Electron、React、PixiJS 与其他前端依赖 | 适用各自 npm 发行包的 LICENSE/NOTICE；准确版本见 pnpm-lock.yaml。 |
| Python、ONNX Runtime、sherpa-onnx 与音频运行依赖 | 适用各自发行包携带的许可；准确版本与来源见 uv.lock。 |
| CUDA/cuDNN 与 Microsoft C++ Runtime | 分别适用 NVIDIA 和 Microsoft 的再分发条款；安装包保留原文。 |
| macOS 语音运行库 | Apple Silicon 安装基于 StreamVox 3.1.2 的 [macOS 集成 wheel](installer/macos/vendor/README.md)，其中包含 [llama.cpp b8683](https://github.com/ggml-org/llama.cpp/releases/tag/b8683) 的 Metal 动态库。SDK 的 LICENSE、NOTICE、第三方声明和依赖许可随应用内 Python 环境保留。 |
| Apple Silicon 与 macOS 桥接 | [MLX](https://github.com/ml-explore/mlx/tree/v0.33.0) 及其 Metal 包、[PyObjC](https://github.com/ronaldoussoren/pyobjc) 适用各自发行包中的许可证。版本和平台标记见 uv.lock。 |
| 轮次检测原生算子接口 | 编译时使用 [ONNX Runtime 1.21.1 C 接口](https://github.com/microsoft/onnxruntime/blob/v1.21.1/include/onnxruntime/core/session/onnxruntime_c_api.h)，适用 ONNX Runtime 的 MIT 许可证。运行库的 LICENSE 与 ThirdPartyNotices 保留在私有 Python 环境中。 |
| LiveKit Server、FFmpeg 与 ffprobe | Windows 使用构建脚本固定的发行物。macOS 本机打包会复制当前安装的 [LiveKit Server](https://github.com/livekit/livekit)、[FFmpeg](https://ffmpeg.org/download.html) 与关联库，在 runtime/licenses/tools 下保留 Homebrew 安装中的许可文件。对外分发时需核对实际编译选项、库版本和相应源码。 |
| Noto Sans SC 字体 | [Google Fonts / Noto CJK](https://github.com/notofonts/noto-cjk)，适用 SIL Open Font License 1.1。 |
| 角色参考素材与用户导入内容 | 不包含在 NearMate 自有代码许可授权中；角色形象、录音和声音权利分别归原权利人。公开素材保留其来源和独立许可，使用者须遵守相应范围。 |

语音模型权重在首次配置时单独下载，不纳入应用源码的 Apache-2.0 授权。S2-Pro 与 Breeze TTS 2 的权重各有独立的使用条件。Breeze 模型目录还包含 `MODEL_LICENSE`。使用和分发前请查看随模型提供的许可及 StreamVox 的 [模型许可表](https://github.com/RoversCode/StreamVox/blob/v3.1.2/docs/model-licenses.md)。


## Apple Silicon 可选语音模型

**Built with Fish Audio**。S2-Pro 适用 [Fish Audio Research License](https://github.com/RoversCode/StreamVox/blob/v3.1.2/third_party/licenses/s2-pro-model.txt)。

**Derived from Breeze TTS 2 by BreezeBlue and licensed for research and non-commercial use only.** 参见 [StreamVox 24k Dual Apple 模型许可](https://github.com/RoversCode/StreamVox/blob/v3.1.2/third_party/licenses/24k-dual-model.txt)。

[StreamVox 24k Realtime Apple](https://www.modelscope.cn/models/ChengHee/StreamVox-24k-Realtime-Apple) 从 StreamVox 24k Dual Apple 进行混合量化，改变了生成模型的投影与解码器精度。两版沿用 BreezeBlue 的同一份许可。下载包含 MODEL_LICENSE、NOTICE 与 Qwen 许可。

两款模型限研究和非商业使用。许可原文分别随 StreamVox 的安装包及下载的对应模型分发，检索安装包时请查看其 dist-info/licenses/third_party/licenses 目录。模型清单和 NOTICE 文件记录了每个原生检查点的来源与修改。
