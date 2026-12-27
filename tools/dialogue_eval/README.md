# NearMate 的插话、句尾和记忆评测

**适用范围**　对话生成继续使用配置的在线服务。语音路径增加中文附和分类、普通句尾的补说宽限和一次声学复查。控制台「设置 → 长期记忆 → 本机语义检索」可选用 E5 Small。Apple Silicon 版在「设置 → 声音与语音 → 接话模型」中支持 Smart Turn 与 VoxTurn 切换。全新安装默认使用 Smart Turn。

## 插话和补说

[Alicization 的中文分类器](https://github.com/kkcc-1/Alicization/blob/9318fa62d713b019d3508f521e31a0114e66feda/src/alicization/turn/models/overlap_textclf_v3en.json)从转写的开头、结尾、字词组合、标点和时长估计用户是否要接管对话。NearMate 保留了中文头中短反应可能用到的 2,135 个系数，原中文头有 29,307 个。[运行代码](../../backend/src/companion/realtime/overlap_reaction.py)在 CPU 上完成一次稀疏加权，不调用对话模型。来源与修改范围见 [NOTICE](../../NOTICE)。

- 说「哦，原来是这样」时，中间字幕「哦，原来是」可以先等等看。说成「哦，原来是这样，不过你算错了」时，后续字幕可以立即发起打断。
- 播报控制、改口、授权、提问和独立业务答复保留原通道。专门的短反应分类不会在有待执行操作时消费用户输入。「停一下」和「听一下」仍由声调与当前播报上下文消歧。
- 普通话轮的声学结束概率刚过 0.70 且低于 0.90 时，最多多留 160 毫秒给补说。声学判断偏向继续、文字判断不确定时，持续静音约 800 毫秒后再做一次声学判断。用户重新开口会取消旧判断，复查失败保留原等待上限。非常明确的未完句不加速。
- 该复查复用已有 ASR 文本，不会改变工具授权、执行前改口规则或将「继续」改成自动执行操作。

回归使用两组离线合成语音。64 段新增录音包含 24 段附和、8 段叫停、32 段正常请求，覆盖两种系统音色。Mac 上原版在 24 段附和中均打断并提交了请求。新逻辑在 Mac 与 Windows 均保留播报。另有 136 段旧录音复查短词、补充指令和听取请求。判断依据为取消目标、取消次数、是否产生新请求。合成语音不能代表所有口音和真实扬声器回声，也不衡量逐字识别准确率。

## Smart Turn 与 VoxTurn

采用 [LiveKit eot-bench-data 中文验证集](https://huggingface.co/datasets/livekit/eot-bench-data/blob/ae834af9e9bddf73d1f550c190aaeb99bf31f523/data/zh/validation-00000-of-00001.parquet)（CC BY 4.0）。这是对 [EOT Bench](https://github.com/livekit/eot-bench) 的专项复测。以下数字只适用于本文的切分和阈值，不可直接对照官方排行榜。

**第一次判断**　344 段真实人机对话，保留标注静音不少于 200 毫秒的 952 个判断点。两个分类器只看到截止该时点的最后 8 秒音频，不足时左补零。每段对话固定进入同一折，四折轮换，仅用其余三折的真句尾校准约 80% 的首轮句尾检出目标。

| 运行路径 | 真句尾检出 / 344 ↑ | 句中误判结束 / 608 ↓ | AUC ↑ | 单次模型中位 / P95 |
| --- | ---: | ---: | ---: | ---: |
| M5 · Smart Turn v3.2，Metal | 274 | 275 | 0.7454 | 4.34 / 4.96 ms |
| M5 · VoxTurn v1，Metal | 277 | 116 | 0.8939 | 39.29 / 44.53 ms |
| Windows · Smart Turn v3.2，CPU | 274 | 275 | 0.7454 | 24.64 / 34.04 ms |
| RTX 4090 · VoxTurn v1，CUDA | 276 | 116 | 0.8939 | 6.68 / 6.72 ms |

在约 80% 的检出目标下，Mac 的句中误判比例从 45.2% 降到 19.1%，相差 26.2 个百分点。以整段录音为单位配对重采样 3,000 次，保留原分折并逐次重算阈值，差值的 95% 百分位区间为 18.30 至 33.45 个百分点。此区间描述数据集抽样变化，无法反映新设备、方言和噪声条件下的差异。

Windows 保留了 NearMate 的 Smart Turn 默认 CPU 后端。计时去掉前 10 次，包含单次特征提取和分类，未含麦克风、网络或回复生成。两种模型的分数分布差异很大。Mac 上都设为 0.70 时，Smart Turn 检出 250 个真句尾，VoxTurn 只检出 37 个。VoxTurn 的 `resume.no` 另测得到 115 个句中误判，CUDA 为 114 个，单独增加该输出的收益有限。

**输入状态机回放**　重新按 32 毫秒一帧用本机 Silero VAD 切分录音，采集声学判断、ASR 耗时和文字 EOU 分数。按同一时间线驱动 NearMate 的输入状态机，记录首次提交最终识别或已缓存文字的时刻。首次提交早于标注的真实句尾即记作提前结束。一段对话只记一次。两次采集得到的结果如下。

| Mac 运行策略 | 提前结束 / 344 ↓ | 未提交 | 其余句尾等待中位 | 其余句尾等待 P90 |
| --- | ---: | ---: | ---: | ---: |
| 原版 | 93 | 16 | 424 ms | 3,354–3,403 ms |
| 开发版 Smart Turn 补说与复查 | 81 | 16 | 436 ms | 1,048 ms |
| VoxTurn 回放，结束 0.175、灰区 0.08 | 60–61 | 16 | 428 ms | 1,204–1,205 ms |

未提交的录音单列，没有当作正常完成。等待分位数只统计未提前且已提交的话轮，各策略分母有差异。回放保留了文字识别耗时和重新开口，未模拟设备音频队列调度、扬声器回声、声纹校验和网络首音。阈值在这批中文数据上探索过。实际体验仍需独立用户录音验证。

**分发范围**　[VoxTurn](https://huggingface.co/AustinXiao/voxturn/tree/fe3d4a319c4e74279544188bd0e8292325852dbc) 的权重和上游代码标注 CC BY-NC 4.0。Apple Silicon 应用在明确选择后可下载约 47 MB 的适配权重和约 1.56 GB 的 [Qwen3-ASR 底座](https://huggingface.co/Qwen/Qwen3-ASR-0.6B-hf/tree/7f1569a48a89f3e3f4dc3a5c9d28bddd903bc76c)。它会运行底座内的语言层，只从选项位置取分类分数，不生成对话。安装包不包含这套权重。重启仅从已有文件恢复。应用和评测工具使用相同的校验与前向实现，不执行模型仓库中的 Python。Windows 的 CUDA 路径仍用于离线研究。

**实际阈值的初判复测**　在同一批 952 个停顿点按本机体验版的固定阈值直接判断，Smart Turn（0.70）检出 250/344 个真句尾，误收 229/608 个句中停顿。VoxTurn（0.175）检出 273/344 个真句尾，误收 115/608 个句中停顿。这组数值使用开发时的校准数据，不能当作独立测试，也不包含后续的文字辅助和补说宽限。

**应用中的判定**　一次开口只选定一个检测器。Smart Turn 保留现有阈值、补说宽限及声学复查。VoxTurn 使用最近 8 秒的 16 kHz 单声道音频，左侧补零，按上表的两个阈值决定是否收尾、等待或进入文字辅助判断。两条路径共用插话、改口和续说逻辑。

已确认打断播报的短答有额外保护。「听一下」等易混短词会留出约 1 秒补说时间，模型中途回退也保留这段时间。若声学分数偏低，但末尾转写已经带有完整句末标点，已打断的请求会再等最多约 2 秒。此时重新开口会丢弃旧转写。这两个时间从首次判定点算起，不应用于没有播报的普通对话、待执行操作或明确叫停。设置显示最近一次初判的模型与总用时，包含超时后回退的等待，不包含用户的停顿和网络响应。

**容错**　两种模型的判断均在后台执行。用户续说时，旧停顿的结果作废，静音帧只计入一次补说时间。VoxTurn 尚未就绪、正在判断前一个停顿或正在恢复时，Smart Turn 可以立即接手。等待 VoxTurn 超过约 400 毫秒时，同一段音频优先交给 CPU 上的 Smart Turn。原进程最多再用 6 秒收走迟到的结果，这段时间不会阻塞收音。持续无响应或退出时，在 5 秒后从本地重试一次。重载后 60 秒内再次失败、分数无效或校验失败时，需要手动重试。切回 Smart Turn 或退出会取消自动重试。

**连续超时**　两路声学判断都未取得分数时，清除上一句的结果，继续使用原有停顿和文字辅助规则。若 60 秒内连续两次发生且两次都实际等待过 VoxTurn，新开口的 30 秒保护期内优先由 Smart Turn 在 CPU 判断。到期复用原进程，无需后台轮询。保护期内已经开始的语句仍按开口时选定的模型处理。

**缓存**　Apple Silicon 应用会在空间充足时尝试额外生成约 1.25 GB 的 FP16 合并权重文件。源文件与派生文件均有单独的完整性校验。未通过校验的派生文件不会被加载。独立回放默认直接使用原始权重，保持评测输入目录只读。[内存与时延的对照实验](../apple_eval/runtime-efficiency.md)另测了文件映射路径。

## 本机长期记忆

[参考的检索设计](https://github.com/kkcc-1/Alicization/blob/9318fa62d713b019d3508f521e31a0114e66feda/src/alicization/harness/memory/store.py)包括后台构建向量、关键词和向量并行查询、用名次融合两路结果以及限制等待时间。NearMate 保留每角色 100 条、每轮最多 6 条与 480 字的上限。对每次提问先估计是否需要个性化，优先避免常识题带出无关条目。对关键词以外的候选额外检查背景相似度和领先幅度，最多补一条。

- 仅编码当前角色已保存的条目。偏好建议经用户确认才会进入索引。向量保留在内存，不额外保存对话、生成向量文件或使用在线向量服务。
- 开关对本机所有角色生效，角色各自的回忆开关独立。打开回忆后，入选条目仍会随问题发送到用户配置的在线对话服务。
- 模型默认关闭。首次开启优先从 ModelScope 下载，失败再试固定的 Hugging Face 版本，逐文件核对字节数与 SHA-256。重启后只有在当前角色开启回忆且有已保存条目时才加载编码器。清空最后一条记忆或关闭回忆后，语义检索回到待用状态。文件缺失时需显式重试。关闭保留模型缓存。
- [multilingual-e5-small](https://huggingface.co/intfloat/multilingual-e5-small/tree/614241f622f53c4eeff9890bdc4f31cfecc418b3) 在 Mac 与 CUDA 共用 FP16 文件，含分词器约 252 MB。Windows 通用版约 135 MB，使用 INT8。Mac 只按需映射词表，MLX 活跃分配约 41 MiB，不含系统文件缓存、分词器或整个进程的其他内存。
- 等待向量最多 18 毫秒，含等待前一次推理结束的时间，不含关键词计算及系统调度。超时、冷启动和模型不可用时继续原有关键词检索。编辑、删除、停用回忆时会使旧结果失效。

| 评测项 | 关键词 | Metal FP16 | CUDA FP16 | Windows CPU INT8 |
| --- | ---: | ---: | ---: | ---: |
| 20 条虚构中文记忆、40 种问法，首位正确 ↑ | 11 | 30 | 30 | 29 |
| 同一组的 32 条无关问题，带出记忆次数 ↓ | 9 | 3 | 3 | 3 |
| 英文单条证据 20 题，前三命中 ↑ | 13 | 17 | 17 | 18 |
| 中文阅读理解 3,219 题，带出记忆次数 ↓ | 477 | 182 | 182 | 177 |

**端到端本机检索耗时**　对 40 条虚构记忆建好索引后，使用短句连续查 200 次，重复 3 轮，取各轮分位数的中位。含查询编码、线程交接、关键词和向量融合，不含模型下载、冷启动与在线对话。下列每轮的及时返回都经过向量使用计数核对。

| 运行路径 | 中位 | P95 | P99 |
| --- | ---: | ---: | ---: |
| Apple M5 · 16 GB · Metal FP16 | 1.39 ms | 1.48 ms | 2.03 ms |
| Windows · RTX 4090 · CUDA FP16 | 1.27 ms | 2.21 ms | 2.34 ms |
| Windows · 同一台机器的 CPU INT8 | 2.54 ms | 2.87 ms | 2.98 ms |

这里的中文小样本用于开发和回归，不能外推成所有用户的正确率。[LongMemEval](https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned/blob/98d7416c24c778c2fee6e6f3006e7a073259d48f/longmemeval_oracle.json) 只取单段用户事实和偏好题，排除不可回答的问题，要求恰好一条用户证据且符合应用的条目限制，放在同一个虚构角色内做检索。该分数不代表原始问答基准。[CMRC 2018 开发集](https://github.com/ymcui/cmrc2018/blob/master/squad-style-data/cmrc2018_dev.json)使用原问题与 60 条虚构记忆交叉，检验常识问题是否带入个人信息，未评测阅读理解答案。

## 复测

在仓库根目录使用项目 Python 和测试依赖。语音数据转换另需 PyArrow 与 soundfile，CUDA 版 VoxTurn 评测另需 PyTorch 与 safetensors。所有输入应是自行准备、允许该用途的文件。评测不使用真实账户或个人记忆库。

```sh
python -m pytest backend/tests tools/dialogue_eval -q
python tools/dialogue_eval/memory.py E5_DIR --backend mlx --longmem longmemeval_oracle.json --cmrc cmrc2018_dev.json
python tools/dialogue_eval/turns.py prepare zh.parquet CLIPS_DIR
python tools/dialogue_eval/turns.py score CLIPS_DIR smart backend/ckpt smart.json
python tools/dialogue_eval/turns.py score CLIPS_DIR metal ASSETS_DIR vox.json
python tools/dialogue_eval/turns.py report CLIPS_DIR smart.json vox.json --recall 0.80 --paired
python tools/dialogue_eval/state_replay.py trace.json --collect zh.parquet --vox metal --assets ASSETS_DIR
python tools/dialogue_eval/state_replay.py trace.json
```

- `E5_DIR` 需要 `tokenizer.json` 和 [文件清单](../../backend/src/companion/personal_memory/e5_assets.py)中对应的 ONNX。Windows 用 `--backend cuda` 或 `--backend int8`。将 `NEARMATE_E5_TEST` 指向另含官方 `onnx/model.onnx` 的测试目录，可运行与 FP32 对照的可选用例。
- `CLIPS_DIR` 是音频窗口的输出目录。将原始中文 Parquet 用作 `zh.parquet`。默认在静音开始后 200 毫秒判断，内存映射的音频和元数据应保留在同一目录。不要将音频或权重加入 Git。
- `ASSETS_DIR` 下需有 `q/model.safetensors`、`q/tokenizer.json`、`vox/voxturn-v1.safetensors` 和 `vox/questions.json`。Windows 研究运行将 `metal` 替换为 `cuda`。另测继续说话的分类头时，在 `score` 命令末尾加 `--task resume`，使用不同输出文件名。
- 在 Apple Silicon 上将 `NEARMATE_VOX_TEST` 设置为 `ASSETS_DIR` 后，运行 `python -m pytest -q backend/tests/core/test_turn_detection.py` 可额外核对真实隔离进程、迟到结果与退出回退。未指定时使用无需下载的测试替身。
- `state_replay.py` 的采集步骤需要本项目语音依赖和已配置的语音识别资产。省略 `--vox` 和 `--assets` 就只复测默认的两条路径。输出是数字时间线，复放过程不会向对话模型发请求。
- 重建中文附和系数可运行 `python tools/dialogue_eval/project_overlap.py overlap_textclf_v3en.json`。脚本只接受文首固定提交中的原文件，写回裁剪后的中文 JSON。
