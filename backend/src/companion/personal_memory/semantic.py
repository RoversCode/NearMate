"""一台设备只加载一个可选编码器。向量只留在内存里，最多缓存一张角色卡。"""

from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor, wait
from pathlib import Path
from threading import Event, RLock
from time import perf_counter

import numpy as np

from companion.personal_memory.e5 import E5Encoder
from companion.personal_memory.e5_assets import load_encoder, native_backend, size_mb
from companion.personal_memory.policy import Lexicon, always_relevant, make_relevance_scorer
from companion.runtime_assets.io import safe_asset_path

# 只用无个人信息的参照句估计当前问题的背景相似度。一条记忆时也能拒绝无关问题。
_REFERENCES = (
    "我想了解一些常识",
    "我平时有自己的习惯",
    "我和你随便聊几句",
    "请帮我完成一个任务",
    "我生活中有许多兴趣爱好",
    "我一般在家处理日常琐事",
    "我有自己的日程和计划",
    "我经常用电脑工作和学习",
    "我喜欢和朋友交流",
    "我对这件事有自己的偏好",
    "我想知道现在的情况",
    "I have a question.",
)
_QUERY_BUDGET = 0.018


# 两类固定的对照问法，仅用于估计本轮是否需要个性化。
# 不读取聊天记录、不更新用户画像，也不在机器之间传递向量。
PERSONAL = (
    "你还记得我说过什么吗",
    "按我喜欢的风格改一下",
    "哪一种比较适合我",
    "我什么时候去练瑜伽",
    "我的家人怎么称呼我",
    "推荐一家我们能吃的店",
    "我休息日一般在哪儿",
    "我要去旅行带什么好",
    "我订票的时候有什么要求",
    "我喜欢哪个品牌",
    "你觉得我会偏爱哪一款",
    "从我现有的设备里选一个",
    "你之前建议我干什么来着",
    "给我安排接下来几天的活动",
    "我最爱的人是谁",
    "厨房里常备的调料有哪些",
    "平时去哪儿买菜比较好",
    "给我列一份适合的食物清单",
    "帮我定制一下我的个人主页",
    "把这几段话整理成我常用的格式",
    "我不擅长哪些运动",
    "那只兔子叫什么来着",
    "周末想放松一下，给点建议",
    "挑个适合睡觉时听的播客",
    "What do I normally order?",
    "Which city did I say I live in?",
    "Please suggest a hobby for me",
    "What would suit my taste?",
    "Where do I work?",
    "When is our usual meeting?",
    "What did I do last time?",
    "What is the name of my fish?",
)
GENERAL = (
    "世界上最高的山是哪座",
    "地球表面有多大",
    "介绍一下冰川的形成原理",
    "为什么树叶会变黄",
    "风力发电是谁发明的",
    "海豚是鱼类吗",
    "讲讲这类问题的定义",
    "咖喱的原产地在哪里",
    "如何清理系统垃圾",
    "手机屏幕坏了怎么修",
    "看一下现在的日期",
    "明天上海气温多少度",
    "这个公园几点关门",
    "这里一共有几个字",
    "矿泉水多少钱一瓶",
    "现在汇率怎么样",
    "请把下一页打开",
    "打开蓝牙",
    "把这个画面放大一点",
    "重新播放这个视频",
    "再说一遍刚才的内容",
    "暂停当前下载",
    "先别回答这个问题",
    "请把下面的话翻译成英语",
    "What is the speed of light?",
    "Explain how a plane flies",
    "How do I reset a password?",
    "How many days in a year?",
    "Who invented paper?",
    "Tell a short story",
    "Turn up the brightness",
    "What time is it?",
)


def intent_direction(samples: np.ndarray) -> np.ndarray:
    """在当前量化精度的 E5 空间中做小规模岭回归，启动时只拟合一次。"""
    target = np.r_[np.ones(len(PERSONAL)), -np.ones(len(GENERAL))]
    weights = np.linalg.solve(samples @ samples.T + 0.1 * np.eye(len(target)), target)
    return (samples.T @ weights).astype(np.float32)


def filter_incidental(
    lexical: list[int], scores: np.ndarray, intent: float, texts: tuple[str, ...]
) -> list[int]:
    # 常识问答中保留称呼、风格和强相关项，过滤碰巧含有相同字词的个人信息。
    if intent >= -0.16:
        return lexical
    return [
        score if score and (scores[i] >= 0.87 or always_relevant(texts[i])) else 0
        for i, score in enumerate(lexical)
    ]


def select_match(scores: np.ndarray, reference: np.ndarray) -> int | None:
    """只补一条。E5 余弦值通常很高，还需显著强于背景和次优结果。"""
    if (
        not scores.size
        or not reference.size
        or not np.isfinite(scores).all()
        or not np.isfinite(reference).all()
    ):
        return None
    best = int(np.argmax(scores))
    score = scores[best]
    if score < max(0.87, np.median(reference) + 0.030, reference.max() + 0.010):
        return None
    if scores.size > 1 and score < np.partition(scores, -2)[-2] + 0.0075:
        return None
    return best


def hybrid_rank(
    lexical: list[int], scores: np.ndarray | None = None, reference: np.ndarray | None = None
) -> list[int]:
    """已有候选按两个排名融合。新增候选必须另过置信度检验，至多一条。"""
    order = sorted((i for i, score in enumerate(lexical) if score), key=lexical.__getitem__, reverse=True)
    if scores is None or reference is None or not np.isfinite(scores).all():
        return order
    best = select_match(scores, reference)
    if len(order) > 1:
        # RRF 使用名次而非原始值，避免把余弦值直接与词频相加。同分沿用原顺序。
        semantic = sorted(order, key=scores.__getitem__, reverse=True)
        if scores[semantic[0]] >= 0.80:
            fusion = {i: 1 / (10 + rank) for rank, i in enumerate(order, start=1)}
            for rank, i in enumerate(semantic, start=1):
                fusion[i] += 1 / (10 + rank)
            order.sort(key=lambda i: (fusion[i], scores[i]), reverse=True)
    if best is not None:
        return [best, *(i for i in order if i != best)]
    return order


def model_directory(root: Path) -> Path:
    return root / "multilingual-e5-small"


def _embed(
    encoder: E5Encoder, texts: tuple[str, ...], cancelled: Event, *, query: bool = False
) -> np.ndarray | None:
    batches = []
    for offset in range(0, len(texts), 8):
        if cancelled.is_set():
            return None
        batches.append(encoder.encode(list(texts[offset : offset + 8]), query=query))
    return np.vstack(batches) if batches else None


class SemanticRecall:
    """单线程串行推理。控制台切换开关、删除记忆都不需要等待推理或网络。"""

    def __init__(self, root: Path):
        self._root = root
        self._backend = native_backend()
        self._lock = RLock()
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="memory-e5")
        self._phase = "off"
        self._progress = ""
        self._cancel = Event()
        self._index_cancel = Event()
        self._key: object | None = None
        self._encoder: E5Encoder | None = None
        self._vectors: np.ndarray | None = None
        self._refs: np.ndarray | None = None
        self._intent: np.ndarray | None = None
        self._query: Future | None = None
        self._closed = False
        if (root / "semantic.enabled").is_file():
            # 先等当前角色的可检索内容。没有记忆或禁用回忆时，不和语音模型争抢启动资源。
            self._phase = "standby"

    def status(self) -> dict:
        with self._lock:
            return {
                "phase": self._phase,
                "backend": self._backend,
                "size_mb": size_mb(self._backend),
                "progress": self._progress,
            }

    def _reset(self) -> None:
        self._cancel.set()
        self._index_cancel.set()
        self._key = self._encoder = self._refs = self._vectors = self._intent = self._query = None
        self._phase, self._progress = "off", ""

    def enable(self, enabled: bool) -> None:
        with self._lock:
            if self._closed:
                raise OSError("记忆服务已关闭")
            marker = safe_asset_path(self._root, "semantic.enabled")
            if enabled:
                if self._phase in {"ready", "preparing", "standby"}:
                    return
                marker.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                marker.touch(mode=0o600)
                self._start(download=True)
            else:
                marker.unlink(missing_ok=True)
                self._reset()

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._reset()
        self._worker.shutdown(wait=False, cancel_futures=True)

    def _start(self, *, download: bool) -> None:
        self._reset()
        self._cancel = Event()
        self._phase, self._progress = "preparing", "正在校验本机模型"
        self._worker.submit(self._initialize, self._cancel, download)

    def _failed(self, cancel: Event) -> None:
        with self._lock:
            if not cancel.is_set():
                self._reset()
                self._phase = "error"

    def _initialize(self, cancel: Event, download: bool) -> None:
        def progress(value: str) -> None:
            with self._lock:
                if not cancel.is_set():
                    self._progress = value

        def should_load() -> bool:
            with self._lock:
                if cancel.is_set():
                    return False
                # prepare 只在有可检索条目时创建有效的索引任务，角色尚未绑定也无需占用模型。
                if self._index_cancel.is_set():
                    self._reset()
                    self._phase = "standby"
                    return False
                return True

        try:
            encoder = load_encoder(
                model_directory(self._root),
                self._backend,
                download=download,
                progress=progress,
                is_cancelled=cancel.is_set,
                should_load=should_load,
            )
            if encoder is None or not should_load():
                return
            refs = _embed(encoder, _REFERENCES, cancel)
            if refs is None:
                return
            samples = _embed(encoder, PERSONAL + GENERAL, cancel, query=True)
            if samples is None:
                return
            intent = intent_direction(samples)
            encoder.encode(["预热"], query=True)
            with self._lock:
                if not cancel.is_set():
                    self._encoder, self._refs, self._intent = encoder, refs, intent
                    self._phase, self._progress = "ready", ""
        except Exception:  # noqa: BLE001 -- 加载器可抛出多种原生推理库的异常
            # 可选模型无法使用时，不能让会话失败，也不向页面或日志带出底层错误正文。
            self._failed(cancel)

    def prepare(self, key: object, texts: tuple[str, ...]) -> None:
        """角色或已确认条目变化时，立即使旧向量失效并在后台重建。"""
        with self._lock:
            if self._phase == "standby" and texts:
                self._start(download=False)
            if self._phase not in {"preparing", "ready"} or key is self._key:
                return
            if not texts and not self._index_cancel.is_set():
                # 上一批已保存条目不再可检索。撤回后台建索引，保留开关和全部本地文件。
                self._reset()
                self._phase = "standby"
                return
            self._index_cancel.set()
            self._key, self._vectors = key, None
            if texts:
                self._index_cancel = Event()
                self._worker.submit(self._build, texts, self._index_cancel)

    def _build(self, texts: tuple[str, ...], cancel: Event) -> None:
        with self._lock:
            encoder = self._encoder
        if encoder is None or cancel.is_set():
            return
        try:
            vectors = _embed(encoder, texts, cancel)
            with self._lock:
                if not cancel.is_set():
                    self._vectors = vectors
        except Exception:  # noqa: BLE001 -- 可选的推理后端不能中断记忆管理
            self._failed(cancel)

    def rank(
        self, key: object, query: str, texts: tuple[str, ...], *,
        lexicon: Lexicon | None = None, voice: bool = False,
    ) -> list[int]:
        """查询向量与关键词并行。冷启动、超时或繁忙时不积压语音轮次。"""
        # Python 3.12 的 Windows monotonic 分辨率可低至 15.625 ms。
        # Keep the MLX voice path inside one audio callback interval, including a previous busy query.
        budget = min(0.008, _QUERY_BUDGET) if voice and self._backend == "mlx" else _QUERY_BUDGET
        deadline = perf_counter() + budget
        with self._lock:
            previous = self._query if self._key is key else None
        expired = False
        if previous is not None and not previous.done():
            # 上一轮超时后原生调用可能仍在运行。等它释放空位，绝不持有写锁，
            # 也不向执行器排队。等待和本次计算共用一个截止时间。
            wait([previous], timeout=max(0.0, deadline - perf_counter()))
            expired = perf_counter() >= deadline

        job = None
        with self._lock:
            cancel, vectors, refs, intent = self._index_cancel, self._vectors, self._refs, self._intent
            if (
                not expired
                and self._key is key
                and vectors is not None
                and refs is not None
                and query.strip()
                and self._encoder is not None
                and (self._query is None or self._query.done())
            ):
                self._query = job = self._worker.submit(self._encoder.encode, [query[:1024]], query=True)
                job.add_done_callback(self._release)
        if lexicon is not None:
            lexical = lexicon.scores(query)
        else:
            relevance = make_relevance_scorer(query)
            lexical = [relevance(text) for text in texts]
        if job is not None:
            try:
                q = job.result(timeout=max(0.0, deadline - perf_counter()))[0]
                if not cancel.is_set():
                    scores = vectors @ q
                    lexical = filter_incidental(lexical, scores, float(intent @ q), texts)
                    return hybrid_rank(lexical, scores, refs @ q)
            except TimeoutError:
                job.cancel()
            except Exception:  # noqa: BLE001 -- 推理库故障时保留原检索
                self._failed(cancel)
        return hybrid_rank(lexical)

    def _release(self, finished: Future) -> None:
        with self._lock:
            if self._query is finished:
                self._query = None
