# NearMate 在 Apple Silicon 上的语音对照

完整语音链路的对照见[资源调度和接话稳定性实测](runtime-efficiency.md)。[回放工具](runtime_contention.py)在临时配置中串行运行多个应用和合成模型，使用同一段输入、独立的本机文字服务和 LiveKit 音轨。[汇总工具](runtime_summary.py)核对各次输入是否相同，保留每轮首响、CPU、进程组内存、读盘和接话结果。若采样中含有整机换入换出计数，汇总还会按轮记录页数增量，不能将其归到单一进程。

可选的 `--mock-desktop` 在开口时回传无截图状态，`--electron` 使用项目的桌面播放组件和静音输出独立检测首响。`--avatar` 会开启 `--electron`，同时加载项目自带的 DeepSeekChibi、动作控制器与口型同步，统计模型更新间隔。桌面观测需要项目的 Node.js 与桌面依赖，所有模式都不读取实际桌面内容。复测命令及指标口径见[回放步骤](runtime-efficiency.md#如何复测)。

## 实测实时版与原版

当前源码的 Mac 虚拟环境包含集成版 StreamVox。先将 `MODELS` 指向两套已校验的模型所在目录，将 `VOICES` 指向含 `breeze-tts-2-gguf/` 的本地音色库。示例使用三个虚构音色，替换成有使用权的音色 ID 即可。每个模型用单独进程，输出文件必须为新路径。

```sh
for model in breeze-tts-2-realtime-apple breeze-tts-2-gguf
do
  NEARMATE_RUNTIME_PROFILE=macos .venv/bin/python tools/apple_eval/breeze_realtime.py \
    --models "$MODELS" --voices "$VOICES" --ids design1 design2 design3 \
    --model "$model" --seed 42 --out "$model.json" || break
done
```

程序按正式的起播逻辑逐包测量，区分 SDK 首包、NearMate 放行首包和预计首响。报告只含模型标识、清单摘要、序号和计时，不写入录音或音色名称。[结果及样本计时](RESULTS.md#实时版与原版的同机对照)可按清单摘要核对。

## 其他验收项目

这一组命令只供开发和复测。安装版直接加载签名包里的声学编码器和 Metal 语言模型。复测环境需要匹配版本的 [StreamVox 3.1.2 源码](https://github.com/RoversCode/StreamVox/tree/v3.1.2) 和 NearMate 的开发依赖。原始录音、转写、逐句记录和盲听材料只在本地保存。发布前单独检查使用条件。

[识别、内存与轮次检测实测结果](RESULTS.md)

## 准备

在 NearMate 仓库根目录使用本项目的 Python 3.12 解释器。下面假定两个仓库同级。首次执行前选择有权使用的独立评测目录，把 [LibriSpeech test-clean.tar.gz](https://www.openslr.org/12/) 放到其中。程序会按固定提交和文件摘要校验 [AISHELL-3](https://www.openslr.org/93/) 的输入及 LibriSpeech 压缩包。

~~~sh
export SV="$(cd ../StreamVox && pwd)"
export PYTHONPATH="$SV:$PWD/backend/src"
export PRIVATE="$HOME/NearMate-evaluation"
export RUN="$PRIVATE/runs" CACHE="$PRIVATE/records"
mkdir -p "$CACHE" "$RUN"
python -m tools.apple_eval.datasets --aishell "$PRIVATE/AISHELL-3" --download \
  --test-clean "$PRIVATE/test-clean.tar.gz" --out "$RUN"
python -m tools.apple_eval.datasets --aishell "$PRIVATE/AISHELL-3" --download --brief --out "$RUN"
~~~

Qwen3-ASR 目录须在本项目的 backend 目录下。将原始通用输入模型目录和原生输入模型目录分开。原生包的两个索引都在时，程序会选 MLX 参数。若只缺其中一个就会拒绝启动。复测可把通用三件套按 `installer/realtime-assets.json` 的原始条目准备到独立目录，运行用户无需另下通用模型。

~~~sh
export UNIVERSAL="$PWD/backend/ckpt/asr-universal"
export NATIVE="$PWD/backend/ckpt/qwen_asr"
~~~

## 识别质量与速度

配对测试在同一进程使用相同的 F16 GGUF 和两个 MLX 编码器。两侧交替先执行，按同一音频的文件摘要配对。第一条额外预热，不纳入统计。普通话指定中文，英语让模型自行识别语种。短应答测试在两种策略中使用相同的原生权重，覆盖整段录音。测试只给出音频和可选的语言，不提供目标句子。

~~~sh
python tools/apple_eval/paired_asr.py --original "$UNIVERSAL" --native "$NATIVE" \
  --runtime --language Chinese --speech "$RUN/asr-balanced" --out "$CACHE/paired-asr-runtime-zh.json"
python tools/apple_eval/paired_asr.py --original "$UNIVERSAL" --native "$NATIVE" \
  --runtime --speech "$RUN/asr-librispeech" --out "$CACHE/paired-asr-runtime-en.json"
python tools/apple_eval/stress_asr.py --model "$NATIVE" --runtime --language Chinese --brief \
  --speech "$RUN/asr-short-zh" --out "$CACHE/stress-asr-runtime-brief.json"
python -m tools.apple_eval.asr_review \
  --panel "$CACHE/paired-asr-runtime-zh.json" "$RUN/asr-balanced" \
  --panel "$CACHE/paired-asr-runtime-en.json" "$RUN/asr-librispeech" \
  --panel "$CACHE/stress-asr-runtime-brief.json" "$RUN/asr-short-zh" \
  --out "$PRIVATE/asr"
~~~

在本机打开 `$PRIVATE/asr/index.html`。页面显示两种转写、替换、漏识、多识和延迟。说话人按组重采样，保留组内全部记录。双语实验应分别报告中文字符错误率和英文词错误率。程序没有把音质、声音自然度和识别准确度合成一个分数。

### 单引擎连续调用

以下测试只加载正式的原生模型，复用一次会话，避免交替装载两个编码器对缓存和占用造成影响。命令需要全新的输出目录。可增加 --macmon 参数指向本机安装的 [macmon](https://github.com/vladkens/macmon)，记录识别调用期间的整机 GPU 活跃率和功耗。测试不会调整系统设置。

~~~sh
python tools/apple_eval/asr_service.py --model "$NATIVE" \
  --panel "$CACHE/paired-asr-runtime-zh.json" "$RUN/asr-balanced" \
  --panel "$CACHE/paired-asr-runtime-en.json" "$RUN/asr-librispeech" \
  --panel "$CACHE/stress-asr-runtime-brief.json" "$RUN/asr-short-zh" \
  --repeat 96 --out "$CACHE/service"
~~~

按录音 SHA-256 关联两轮输入。种子 32504 打乱完整清单，先单独测一次首条识别，随后跑完整清单，最后重复清单前 96 条观察内存、延迟和文本变化。整个流程不清空进程缓存。计时从调用识别开始到完整文本返回，不含文件读取和录音时间。按语言分别看样本构成与尾延迟，再用总识别时间除以总音频长度计算加权 RTF。summary.json 记录输出一致性、分位数和峰值，trace.private.json 记录逐条耗时和摘要，只供本地排查。

### 边界、长输入和缓存

使用真实语音，在 12 秒边界之后开始、结束后只多 1 毫秒、从中间切开、极低电平切开。后两种条件使用相同的样本，极低电平组把峰值缩放到 2⁻¹¹。另测各 12 个长度的零输入和低电平白噪声。空返回仅对无语音输入算正确。用完整录音评估错字，单独报告不完整前缀的错误及匹配字数。

~~~sh
python tools/apple_eval/stress_asr.py --model "$NATIVE" --runtime --boundaries --language Chinese \
  --speech "$RUN/asr-balanced" --out "$CACHE/boundaries-zh.json"
python tools/apple_eval/stress_asr.py --model "$NATIVE" --runtime --boundaries \
  --speech "$RUN/asr-librispeech" --out "$CACHE/boundaries-en.json"
python tools/apple_eval/asr_shapes.py --model "$NATIVE" --passes 4 \
  --speech "$RUN/asr-balanced/SSB0261-100-0-000.wav" --out "$CACHE/shapes.json"
python tools/apple_eval/streaming_asr.py --model "$NATIVE" \
  --speech "$RUN/asr-balanced" --out "$CACHE/prefix.json"
~~~

分块检测只在前文仍无稳定文本、整个有效窗口都很安静时增加一次自动语种解码。两次解码使用同一份声学特征。如果探测返回非空，仍按原请求的语言和历史回退策略转写。自动语种会产生语种头，移除时同步调整稳定词元和热词分数。生成使用上游配置中的两个结束标记。

## 上游精度

这个对照需要另一个具备相同应用依赖的研究环境，另外安装 PyTorch 2.12.1 和 Transformers 4.57.6。在本机准备 [Qwen3-ASR 源码](https://github.com/QwenLM/Qwen3-ASR/tree/7c6daf77a2421100f5fb066495372c00129d39ff) 和[原始权重](https://huggingface.co/Qwen/Qwen3-ASR-0.6B/tree/5eb144179a02acc5e5ba31e748d22b0cf3e303b0)。工具会验证关键实现、权重和生成配置的摘要。

~~~sh
PYTORCH_ENABLE_MPS_FALLBACK=0 HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 \
  python tools/apple_eval/asr_original.py --runtime --code "$PRIVATE/Qwen3-ASR" \
  --weights "$PRIVATE/Qwen3-ASR-0.6B" --native "$NATIVE" \
  --speech "$RUN/asr-balanced" "$RUN/asr-librispeech" --out "$CACHE/asr-upstream"
python -m tools.apple_eval.recognition --official "$CACHE/asr-upstream" \
  --out "$CACHE/asr-upstream-summary.json"
~~~

控制声学输入、提示模板和贪心采样。双方共享相同的梅尔谱，原始网络以 FP32 在 MPS 执行，候选以 MLX 和 llama.cpp Metal 执行。记录隐藏向量误差、首个词元的概率散度、停止情况和文本差异。每个说话人用两条录音。另取 48 段的五种短片段，单独比较第一个卷积块的补零策略。此实验不能代替完整转写测试。

## 合成语音的独立转写

TTS 的自动评测固定使用同一套通用编码器、Metal 后端、12 秒窗口与历史提示模板。要复现 3.1 的对照，使用下列命令。请为同一实验的所有模型和精度使用相同目录、识别器与断句设置。

~~~sh
python tools/apple_eval/transcribe.py --reader study --model "$UNIVERSAL" \
  --out "$CACHE/asr" "$RUN/reference" "$RUN/candidate"
~~~

指定 `--chinese` 或 `--english-only` 可分别追加语言对照，输出到独立的 `asr-zh` 和 `asr-en` 目录。原实验使用 GGUF 和回合结束标记。新运行省略 `--reader` 时采用官方双终点。缓存会检查模型、语言和终止策略。请把跨读者、跨语种的差异和实际音频对照阅读。

语气、声纹、波形、功耗、分包和盲听的命令见 [StreamVox 测试手册](https://github.com/RoversCode/StreamVox/blob/v3.1.2/docs/apple-evaluation.md)。playout.py 根据真实分包时间重放 NearMate 的估时和缓冲策略，不能代表实体声卡延迟。turns.py 使用同样的测试音频和标注对照轮次检测器，仅报告分数和阈值判断差异。


### 起播和首响

在 NearMate 项目中执行下列命令。第一项适用于正常的 SDK 音频分包记录，第二项追加 Breeze 的换序压力测试。

~~~sh
python tools/apple_eval/playout.py --with-gate --out "$CACHE/playout" "$RUN/candidate"
python tools/apple_eval/playout.py --with-gate --orders 64 --out "$CACHE/playout" "$RUN/breeze"
~~~

每条语音从提交文本时算起。播放缓冲依据文本时长估计、历史语速和实际到包间隔决定何时放行，不使用将来的分包信息。3.1.2 起还会读取首包时的预填充数据和计划分包时长。播放器先用 5 毫秒窗口保护微弱声音，保持至少 16 毫秒的起音余量，在接近零的采样点起播。开头本来更短时完整保留。预计首响继续按原始 10 毫秒检测窗口计算，计入达到正常音量前的播放等待和供音缺口。被裁掉的静音不计入播放余量。旧记录缺少分包计划时走兼容估计。没有检测到人声的样本单列。录音量化采用四舍五入，实际应用转为 PCM16 时向零截断，接近检测阈值的帧可能受此影响。理论最短无缺口起播时刻仅用于事后对照。

换序实验按进程和说话人分组，固定随机种子 620190。在同一组里打乱整句顺序，每次播放结束后留出半秒，重算语速历史。对照使用相同缓冲逻辑，关闭 Breeze 的长短句保护范围。统计的是同一批录音被重复回放时出现缺口的次数。这些重放不会增加独立样本量，也无法覆盖实际通话时所有资源争用。

## 轮次结束判断

该命令使用开发安装中的预编译 nearmate-turn。在具有 SME 的 Apple 芯片上可一次验证三个模型。在其他 Apple 芯片上追加 --models smart，文本模型继续使用原始 ONNX。正式打包时提前生成两份引用原始权重的小计算图。开发复测可提前生成在独立目录，也可让复测程序在内存中生成。

~~~sh
python tools/apple_eval/turns.py --assets "$PWD/backend/ckpt" \
  --speech "$RUN/asr-balanced" "$RUN/asr-librispeech" --out "$CACHE/turns"
~~~

Smart Turn 对每条录音的完整波形及前 62% 波形各算一次，双方使用同一份输入特征。文本模型取清洗后的完整句子和前半句。中文模型只取中文输入，多语种模型覆盖中英两组。参照原始 ONNX 比较绝对分数差和各阈值的判断差异。只有 Smart Turn 的 GPU 路径计时。朗读中点和终点不是真人对话中的意图标签，结果只说明转换前后的行为一致性。
