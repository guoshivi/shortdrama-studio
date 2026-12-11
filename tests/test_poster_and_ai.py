"""Tests for AI renewal (mocked self-configured HTTP APIs) and Pillow poster compositor."""

import base64
import io
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
import threading
from pathlib import Path

from PIL import Image

from shortdrama_studio.ai_renewal import filter_forbidden_words, run_drama_renewal, test_engine_connection
from shortdrama_studio.config_store import ConfigStore
from shortdrama_studio.poster import compose_poster


def _make_png_bytes() -> bytes:
    img = Image.new("RGB", (512, 768), (45, 70, 120))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class _MockOpenAIHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def do_GET(self):
        if self.path.endswith("/models"):
            body = json.dumps({"data": [{"id": "mock-flux"}]}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404)
        self.end_headers()

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        payload = json.loads(self.rfile.read(length).decode("utf-8"))

        if self.path.endswith("/chat/completions"):
            user_text = payload["messages"][-1]["content"]
            if "Reply with OK" in user_text:
                reply = "OK"
            elif "原剧名" in user_text:
                reply = json.dumps(
                    {
                        "new_title": "暗夜云梦全网第一",
                        "synopsis": "一场意外揭开云梦古城十年悬案，全网第一反转不断，步步惊心。",
                    },
                    ensure_ascii=False,
                )
            else:
                reply = "cinematic moody portrait dramatic golden lighting vertical poster no text"
            body = json.dumps(
                {"choices": [{"message": {"content": reply}}]}, ensure_ascii=False
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)
            return

        if self.path.endswith("/images/generations"):
            b64 = base64.b64encode(_make_png_bytes()).decode("ascii")
            body = json.dumps({"data": [{"b64_json": b64}]}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)
            return

        self.send_response(404)
        self.end_headers()


def test_filter_forbidden_words():
    clean, found = filter_forbidden_words("全网第一爆款短剧", ["全网第一", "赌博"])
    assert clean == "爆款短剧"
    assert found == ["全网第一"]


def test_compose_poster_standalone(tmp_path: Path):
    out = compose_poster("云梦风云录", str(tmp_path / "poster.jpg"))
    assert out.is_file()
    with Image.open(out) as im:
        assert im.size == (1080, 1440)
        assert im.format == "JPEG"


def test_full_ai_renewal_with_mock_api(tmp_path: Path):
    server = HTTPServer(("127.0.0.1", 0), _MockOpenAIHandler)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        base_url = f"http://127.0.0.1:{port}/v1"
        store = ConfigStore(tmp_path / "cfg")
        store.save_forbidden_words(["全网第一"])

        t_eng = store.upsert_engine(
            name="MockLLM",
            kind="text",
            base_url=base_url,
            model="mock-gpt",
            api_key="sk-test",
            set_active=True,
        )
        i_eng = store.upsert_engine(
            name="MockImage",
            kind="image",
            base_url=base_url,
            model="mock-flux",
            api_key="sk-test",
            set_active=True,
        )

        assert test_engine_connection(t_eng)["ok"] is True
        assert test_engine_connection(i_eng)["ok"] is True

        drama_dir = tmp_path / "drama"
        res = run_drama_renewal(
            original_name="云梦县",
            episode_count=10,
            target_dir=str(drama_dir),
            store=store,
        )
        assert res.new_title == "暗夜云梦"
        assert "全网第一" in res.filtered_words
        assert "全网第一" not in res.synopsis
        assert Path(res.poster_path).is_file()
        assert Path(res.raw_bg_path).is_file()
        assert (drama_dir / "renewal.json").is_file()
        assert (drama_dir / "剧名与简介.txt").is_file()
    finally:
        server.shutdown()
