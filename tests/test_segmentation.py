"""Unit tests for head/tail trimming, silence-snapped splitting, and short-tail merging."""

from shortdrama_studio.ffmpeg_engine import plan_segments


def test_short_video_not_split():
    segs = plan_segments(
        total_duration=70.0,
        trim_head_sec=3.5,
        trim_tail_sec=4.5,
        min_sec=45.0,
        max_sec=91.0,
        target_sec=72.0,
        cut_mode="time",
    )
    assert len(segs) == 1
    assert segs[0].start_sec == 3.5
    assert segs[0].end_sec == 65.5
    assert segs[0].duration_sec == 62.0


def test_very_short_video_keeps_full_duration():
    segs = plan_segments(total_duration=6.0, trim_head_sec=3.5, trim_tail_sec=4.5)
    assert len(segs) == 1
    assert segs[0].start_sec == 0.0
    assert segs[0].end_sec == 6.0


def test_time_split_rebalances_short_tail():
    # Effective duration = 120 - 8 = 112s -> cannot fit in 1 seg (>91s), should balance into 2 valid segs in [45, 91]
    segs = plan_segments(
        total_duration=120.0,
        trim_head_sec=3.5,
        trim_tail_sec=4.5,
        min_sec=45.0,
        max_sec=91.0,
        target_sec=72.0,
        cut_mode="time",
    )
    assert len(segs) == 2
    for s in segs:
        assert 45.0 <= s.duration_sec <= 91.0
    assert abs(sum(s.duration_sec for s in segs) - 112.0) < 0.01


def test_silence_snapped_split_prefers_silence_point():
    # Effective window: 3.5 .. 153.5 (150s). Ideal midpoint = 78.5s.
    # Place silence at 74.2s -> should snap to 74.2s.
    segs = plan_segments(
        total_duration=158.0,
        trim_head_sec=3.5,
        trim_tail_sec=4.5,
        min_sec=45.0,
        max_sec=91.0,
        target_sec=72.0,
        cut_mode="silence",
        silence_points=[20.0, 74.2, 130.0],
    )
    assert len(segs) == 2
    assert segs[0].end_sec == 74.2
    assert segs[1].start_sec == 74.2
    for s in segs:
        assert 45.0 <= s.duration_sec <= 91.0


def test_long_video_multiple_segments_no_short_tail():
    # Effective duration = 260 - 8 = 252s -> 4 segments all inside [45, 91]
    segs = plan_segments(
        total_duration=260.0,
        trim_head_sec=3.5,
        trim_tail_sec=4.5,
        min_sec=45.0,
        max_sec=91.0,
        target_sec=72.0,
        cut_mode="time",
    )
    assert len(segs) >= 3
    for s in segs:
        assert 45.0 <= s.duration_sec <= 91.0
    assert abs(segs[-1].end_sec - 255.5) < 0.01
