"""Unit tests for ConfigStore and source directory scanner."""

from pathlib import Path

from shortdrama_studio.config_store import ConfigStore
from shortdrama_studio.scanner import parse_episode_filename, scan_source_directory


def test_parse_episode_filename_patterns():
    assert parse_episode_filename("云梦县-第1集.mp4", "默认") == ("云梦县", 1)
    assert parse_episode_filename("云梦县_第12集.mp4", "默认") == ("云梦县", 12)
    assert parse_episode_filename("第3集.mp4", "霸总归来") == ("霸总归来", 3)
    assert parse_episode_filename("逆袭-EP05.mp4", "默认") == ("逆袭", 5)
    assert parse_episode_filename("07.mp4", "暗夜追踪") == ("暗夜追踪", 7)


def test_scan_source_directory_nested_and_flat(tmp_path: Path):
    d1 = tmp_path / "云梦县"
    d1.mkdir()
    (d1 / "云梦县-第2集.mp4").write_bytes(b"0" * 1024)
    (d1 / "云梦县-第1集.mp4").write_bytes(b"0" * 2048)

    dramas = scan_source_directory(str(tmp_path))
    assert len(dramas) == 1
    assert dramas[0].drama_name == "云梦县"
    assert dramas[0].episode_count == 2
    assert [e.episode_index for e in dramas[0].episodes] == [1, 2]


def test_config_store_engines_and_presets(tmp_path: Path):
    store = ConfigStore(tmp_path / "cfg")

    p = store.apply_preset("轻量化分发(720P)")
    assert p.resolution == "720x1280"
    assert p.audio_bitrate_kbps == 96

    t1 = store.upsert_engine(
        name="DeepSeek",
        kind="text",
        base_url="https://api.deepseek.com/v1/",
        model="deepseek-chat",
        api_key="sk-secret-1234567890",
        set_active=True,
    )
    i1 = store.upsert_engine(
        name="Flux",
        kind="image",
        base_url="https://api.siliconflow.cn/v1",
        model="FLUX.1-schnell",
        api_key="sk-img-9876543210",
        set_active=True,
    )

    assert store.get_active_engine("text").id == t1.id
    assert store.get_active_engine("image").id == i1.id

    masked = store.list_engines(mask_keys=True)
    assert masked["engines"][0]["api_key_masked"].startswith("sk-s")

    # Editing without re-sending api_key preserves original key
    store.upsert_engine(
        engine_id=t1.id,
        name="DeepSeek-V3",
        kind="text",
        base_url="https://api.deepseek.com/v1",
        model="deepseek-chat",
        api_key="",
    )
    assert store.get_engine(t1.id).api_key == "sk-secret-1234567890"
    assert store.delete_engine(i1.id) is True
    assert store.get_active_engine("image") is None
