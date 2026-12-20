"""首段等待包含实际的静音门控和保留的起音，逐包延迟不直接等于扬声器延迟。"""

import pytest

from installer.macos.benchmark import audible_start


@pytest.mark.parametrize("rate", [16000, 24000, 44100])
def test_first_sound_includes_gate_release_and_preserved_silence(rate):
    silence = bytes(2 * rate // 10)
    voice = b"\x00\x03" * (rate // 20)
    assert audible_start([voice], [0.15], rate) == pytest.approx((0.15, 0.15))
    assert audible_start([silence + voice], [0.3], rate) == pytest.approx((0.3, 0.4))
    release, onset = audible_start([silence * 3, silence, voice], [0.2, 0.29, 0.4], rate)
    assert release == pytest.approx(0.4)
    assert onset == pytest.approx(0.6)


def test_silent_output_is_not_successful_speech():
    with pytest.raises(RuntimeError, match="非静音"):
        audible_start([bytes(10000)], [0.2], 16000)
