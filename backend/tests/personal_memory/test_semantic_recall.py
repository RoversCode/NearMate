"""本机语义检索的启用、角色隔离、时限和故障退路。"""

import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import numpy as np
import pytest
from companion.personal_memory import semantic
from companion.personal_memory.service import MemoryConflict, PersonalMemory

BOOK = "我喜欢悬疑推理小说"
ASK = "给我推荐一本侦探故事"
OTHER = "我在学西班牙语"


def change(mem, verb, role="a", **kwargs):
    return mem.change(role, mem.snapshot(role)["revision"], verb, **kwargs)


def until(check, timeout=3):
    deadline = time.monotonic() + timeout
    while not check():
        if time.monotonic() > deadline:
            pytest.fail("语义引擎没有在预期时间内变为可用状态")
        time.sleep(0.005)


class FakeEncoder:
    def __init__(self):
        self.calls = []
        self.started, self.block = Event(), Event()

    def encode(self, texts, *, query):
        self.calls.append((tuple(texts), query))
        if texts == [ASK]:
            self.started.set()
            if self.block.is_set():
                self.release.wait(2)
        matrix = np.zeros((len(texts), 384), np.float32)
        for row, text in zip(matrix, texts, strict=True):
            row[0 if text in (BOOK, ASK) else 1] = 1
        return matrix


@pytest.fixture()
def memory(tmp_path, monkeypatch):
    fake = FakeEncoder()
    fake.release = Event()
    monkeypatch.setattr(semantic, "load_encoder", lambda *a, **kw: fake)
    store = PersonalMemory(tmp_path)
    yield store, fake
    fake.release.set()
    store.close()


def test_needs_both_absolute_similarity_and_contrast_even_for_one_entry():
    choose = semantic.select_match
    refs = np.array([0.80, 0.81, 0.812, 0.83])
    assert choose(np.array([0.885]), refs) == 0
    assert choose(np.array([0.83]), refs) is None
    assert choose(np.array([0.855, 0.89]), refs) == 1
    assert choose(np.array([0.88, 0.881]), refs) is None
    assert choose(np.array([0.9]), refs + 0.07) is None
    assert choose(np.array([np.nan, 0.9]), refs) is None
    assert choose(np.array([]), refs) is None


def test_confirmed_only_scoped_cached_and_opt_in(memory, tmp_path):
    mem, fake = memory
    mem.suggest("a", BOOK)
    pending = mem.snapshot("a")
    assert pending["semantic"]["phase"] == "off"
    assert "semantic" not in mem.snapshot("a", pending_only=True)
    assert not mem.recall("a", ASK) and not fake.calls
    old = mem.snapshot("b")["revision"]
    change(mem, "semantic", enabled=True)
    until(lambda: mem.snapshot("a")["semantic"]["phase"] == "standby")
    assert mem._semantic._encoder is None
    assert not mem.recall("a", ASK)
    assert all(BOOK not in texts for texts, _ in fake.calls)
    with pytest.raises(MemoryConflict):
        mem.change("b", old, "semantic", enabled=False)
    saved = change(mem, "confirm", id=pending["suggestions"][0]["id"])
    until(lambda: mem.recall("a", ASK) == [BOOK])
    assert mem.recall("a", ASK) == [BOOK]
    assert sum(BOOK in texts for texts, _ in fake.calls) == 1
    change(mem, "add", role="b", text=OTHER)
    assert not mem.recall("b", ASK)
    until(lambda: mem.recall("a", ASK) == [BOOK])
    change(mem, "recall", enabled=False)
    assert mem.recall("a", ASK) == []
    change(mem, "recall", enabled=True)
    until(lambda: mem.recall("a", ASK) == [BOOK])
    change(mem, "edit", id=saved["entries"][0]["id"], text=OTHER)
    assert not mem.recall("a", ASK)
    assert all(BOOK.encode() not in p.read_bytes() for p in tmp_path.rglob("*") if p.is_file())
    change(mem, "semantic", enabled=False)
    assert mem.snapshot("a")["semantic"]["phase"] == "off"


def test_slow_query_does_not_delay_or_poison_next_turn(memory):
    mem, fake = memory
    change(mem, "add", text=BOOK)
    change(mem, "semantic", enabled=True)
    until(lambda: mem.recall("a", ASK) == [BOOK])
    fake.block.set()
    fake.started.clear()
    start = time.monotonic()
    assert mem.recall("a", ASK) == []
    assert time.monotonic() - start < 0.25
    assert fake.started.is_set()
    assert mem.recall("a", "你喜欢的小说呢") == [BOOK]
    fake.release.set()
    assert not mem.recall("a", "这颗星球几岁？")


def test_concurrent_forget_invalidates_even_lexical_result(memory):
    mem, fake = memory
    change(mem, "add", text=BOOK)
    change(mem, "semantic", enabled=True)
    until(lambda: mem.recall("a", ASK) == [BOOK])
    start, release = Event(), Event()
    original = fake.encode

    def slow(texts, *, query):
        if query:
            start.set()
            release.wait(2)
        return original(texts, query=query)

    fake.encode = slow
    with ThreadPoolExecutor(max_workers=1) as pool:
        task = pool.submit(mem.recall, "a", "给我推荐推理小说")
        assert start.wait(1)
        change(mem, "clear")
        release.set()
        assert task.result() == []


def test_failed_load_keeps_keywords_and_explicit_retry_is_required(tmp_path, monkeypatch):
    modes = []

    def bad(*a, **kw):
        modes.append(kw["download"])
        raise RuntimeError("private debug info")

    monkeypatch.setattr(semantic, "load_encoder", bad)
    for _ in range(2):
        mem = PersonalMemory(tmp_path)
        try:
            if not modes:
                change(mem, "add", text=BOOK)
                change(mem, "semantic", enabled=True)
            until(lambda mem=mem: mem.snapshot("a")["semantic"]["phase"] == "error")
            assert "private" not in str(mem.snapshot("a")["semantic"])
            assert mem.recall("a", "推理小说") == [BOOK]
        finally:
            mem.close()
    assert modes == [True, False]


def test_cancel_while_downloading_never_activates(tmp_path, monkeypatch):
    started, cancelled = Event(), Event()

    def load(*a, **kw):
        started.set()
        until(kw["is_cancelled"])
        cancelled.set()
        return FakeEncoder()

    monkeypatch.setattr(semantic, "load_encoder", load)
    mem = PersonalMemory(tmp_path)
    try:
        change(mem, "semantic", enabled=True)
        assert started.wait(2)
        change(mem, "semantic", enabled=False)
        assert cancelled.wait(2)
        assert mem.snapshot("a")["semantic"]["phase"] == "off"
    finally:
        mem.close()


@pytest.mark.skipif(not os.getenv("NEARMATE_E5_TEST"), reason="optional real E5 model comparison")
def test_real_cached_model_loaded_in_background(tmp_path, monkeypatch):
    directory = Path(os.environ["NEARMATE_E5_TEST"])
    monkeypatch.setattr(semantic, "model_directory", lambda root: directory)
    mem = PersonalMemory(tmp_path)
    try:
        change(mem, "add", text=BOOK)
        change(mem, "semantic", enabled=True)
        until(lambda: mem.recall("a", ASK) == [BOOK], timeout=15)
        assert mem.recall("a", "八乘九等于几？") == []
        change(mem, "semantic", enabled=False)
        assert not mem.recall("a", ASK)
    finally:
        mem.close()


def test_semantic_only_needs_a_clear_lead_on_realistic_confusable_questions():
    background = np.array([0.801, 0.812, 0.825, 0.830])
    assert semantic.select_match(np.array([0.846, 0.859]), background) is None
    assert semantic.select_match(np.array([0.892, 0.898]), background) is None
    assert semantic.select_match(np.array([0.852, 0.905]), background) == 1


def test_clear_semantic_match_beats_incidental_character_overlap(memory):
    mem, _ = memory
    change(mem, "add", text=BOOK)
    change(mem, "add", text="我给我家金鱼取名阿福")
    assert mem.recall("a", ASK)[0] != BOOK
    change(mem, "semantic", enabled=True)
    until(lambda: BOOK in mem.recall("a", ASK))
    result = mem.recall("a", ASK)
    assert result[0] == BOOK and result.count(BOOK) == 1


def test_reordering_does_not_admit_weak_semantic_only_candidates():
    scores = np.array([0.810, 0.841, 0.849, 0.782])
    background = np.array([0.80, 0.815, 0.79])
    rank = semantic.hybrid_rank
    assert rank([9, 3, 0, 0], scores, background) == [1, 0]
    assert rank([0, 0, 0, 0], scores, background) == []
    assert rank([9, 3, 0, 0], np.array([0.810, 0.841, 0.940, 0.92]), background) == [2, 1, 0]
    assert rank([9, 3, 0, 0], np.array([0.9, 0.9, 0.901, 0.901]), background) == [0, 1]
    assert rank([9, 3, 0, 0], np.array([np.nan, 0.8, 0.901, 0.901]), background) == [0, 1]


def test_impersonal_question_avoids_incidental_words_but_keeps_style():
    scores = np.array([0.844, 0.87, 0.805])
    refs = np.array([0.81, 0.82, 0.84])
    rows = ("我家养了一只鹦鹉", "我收藏机械表", "请用简短的中文回答")
    assert semantic.filter_incidental([3, 0, 1], scores, -0.8, rows) == [0, 0, 1]
    assert semantic.filter_incidental([3, 0, 1], scores, 0.8, rows) == [3, 0, 1]
    assert semantic.select_match(scores, refs) == 1


def test_intent_boundary_fits_prototypes_without_user_training_data():
    count = len(semantic.PERSONAL) + len(semantic.GENERAL)
    matrix = np.zeros((count, 384), dtype=np.float32)
    matrix[: len(semantic.PERSONAL), 0] = 1
    matrix[len(semantic.PERSONAL) :, 1] = 1
    gate = semantic.intent_direction(matrix)
    assert gate @ matrix[0] > 0.5
    assert gate @ matrix[-1] < -0.5


def test_completed_query_can_be_replaced_even_when_cleanup_is_late(memory, monkeypatch):
    mem, _ = memory
    change(mem, "add", text=BOOK)
    change(mem, "semantic", enabled=True)
    until(lambda: mem.recall("a", ASK) == [BOOK])
    # Future 先唤醒等待者，再执行完成回调，下一轮可能在回调前拿到锁。
    monkeypatch.setattr(mem._semantic, "_release", lambda _: None)
    assert mem.recall("a", ASK) == [BOOK]
    assert mem.recall("a", ASK) == [BOOK]


def test_query_time_budget_uses_precise_clock(memory, monkeypatch):
    mem, _ = memory
    change(mem, "add", text=BOOK)
    change(mem, "semantic", enabled=True)
    until(lambda: mem.recall("a", ASK) == [BOOK])
    # Windows 上 GetTickCount64 每 15.625ms 跳变一次，不能用于扣减 18ms 的预算。
    readings = iter([0.001, 0.002])
    monkeypatch.setattr(semantic, "perf_counter", lambda: next(readings))
    assert mem.recall("a", ASK) == [BOOK]
    assert next(readings, None) is None


def test_one_timed_out_query_does_not_force_a_burst_of_keyword_fallbacks(memory, monkeypatch):
    from threading import Timer

    mem, fake = memory
    change(mem, "add", text=BOOK)
    change(mem, "semantic", enabled=True)
    until(lambda: mem.recall("a", ASK) == [BOOK])
    fake.started.clear()
    fake.block.set()
    assert not mem.recall("a", ASK)
    assert fake.started.is_set()
    # 暂时放宽单元测试的时间，避免定时器精度影响并发顺序。
    monkeypatch.setattr(semantic, "_QUERY_BUDGET", 0.25)
    release = Timer(0.03, fake.release.set)
    release.start()
    try:
        assert mem.recall("a", ASK) == [BOOK]
    finally:
        release.join()


def test_enabled_empty_role_does_not_start_encoder_on_boot_and_last_removal_releases_it(tmp_path, monkeypatch):
    loads = []

    def load(*args, **kwargs):
        loads.append(kwargs["download"])
        return FakeEncoder()

    (tmp_path / "semantic.enabled").touch()
    monkeypatch.setattr(semantic, "load_encoder", load)
    mem = PersonalMemory(tmp_path)
    try:
        mem.prewarm("a")
        assert mem.snapshot("a")["semantic"]["phase"] == "standby"
        assert not loads and not mem.recall("a", ASK)
        mem.suggest("a", BOOK)
        assert not loads
        change(mem, "add", text=BOOK)
        until(lambda: mem.recall("a", ASK) == [BOOK])
        assert loads == [False]
        change(mem, "recall", enabled=False)
        assert mem.snapshot("a")["semantic"]["phase"] == "standby"
        assert mem._semantic._encoder is None and not mem.recall("a", ASK)
        change(mem, "recall", enabled=True)
        until(lambda: mem.recall("a", ASK) == [BOOK])
        change(mem, "clear")
        assert mem.snapshot("a")["semantic"]["phase"] == "standby"
        assert loads == [False, False] and mem._semantic._encoder is None
        assert (tmp_path / "semantic.enabled").is_file()
        change(mem, "semantic", enabled=False)
        assert mem.snapshot("a")["semantic"]["phase"] == "off"
    finally:
        mem.close()


@pytest.mark.parametrize("add_during_download", [False, True])
def test_empty_enable_verifies_assets_and_only_builds_when_entries_exist(
    tmp_path, monkeypatch, add_during_download
):
    from companion.personal_memory import e5_assets

    started, resume = Event(), Event()
    files, loads = [], []

    def download(*_args, **_kwargs):
        files.append("download")
        started.set()
        assert resume.wait(2)

    def build(*args):
        loads.append(1)
        return FakeEncoder()

    monkeypatch.setattr(e5_assets, "download_fixed_asset", download)
    monkeypatch.setattr(e5_assets, "verify_asset", lambda *a, **k: files.append("verify"))
    monkeypatch.setattr(e5_assets, "E5Encoder", build)
    mem = PersonalMemory(tmp_path)
    try:
        change(mem, "semantic", enabled=True)
        assert started.wait(2)
        if add_during_download:
            change(mem, "add", text=BOOK)
        resume.set()
        mem._semantic._worker.submit(lambda: None).result(timeout=3)
        assert files == ["download", "download"]
        if not add_during_download:
            assert mem.snapshot("a")["semantic"]["phase"] == "standby"
            assert loads == [] and mem._semantic._encoder is None
            change(mem, "add", text=BOOK)
        until(lambda: mem.recall("a", ASK) == [BOOK])
        assert loads == [1]
        assert files.count("verify") == (0 if add_during_download else 2)
    finally:
        resume.set()
        mem.close()


def test_download_finishing_before_role_binding_defers_native_allocation(tmp_path, monkeypatch):
    from companion.personal_memory import e5_assets

    allocations = []
    monkeypatch.setattr(e5_assets, "download_fixed_asset", lambda *a, **kw: None)
    monkeypatch.setattr(e5_assets, "verify_asset", lambda *a, **kw: None)
    monkeypatch.setattr(e5_assets, "E5Encoder", lambda *args: allocations.append(1) or FakeEncoder())
    recall = semantic.SemanticRecall(tmp_path)
    try:
        recall.enable(True)
        recall._worker.submit(lambda: None).result(timeout=3)
        assert not allocations and recall.status()["phase"] == "standby"
        recall.prepare(object(), (BOOK,))
        recall._worker.submit(lambda: None).result(timeout=3)
        assert allocations == [1] and recall.status()["phase"] == "ready"
    finally:
        recall.close()
