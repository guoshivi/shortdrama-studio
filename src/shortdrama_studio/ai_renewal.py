"""Self-configured AI renewal client (OpenAI-compatible Text LLM + Image Generation APIs)."""

from __future__ import annotations

import base64
import json
import re
import time
from pathlib import Path
from typing import Callable, Optional

import httpx

from .config_store import ConfigStore
from .models import EngineProfile, PromptConfig, RenewalResult
from .poster import compose_poster


def sanitize_filename(name: str) -> str:
    """Make a drama title safe as a Windows/POSIX directory and file name."""
    cleaned = re.sub(r'[\\/:*?"<>|\r\n\t]+', "", name).strip(" .。，《》\"'“”")
    return cleaned or "焕新短剧"


def filter_forbidden_words(text: str, forbidden_words: list[str]) -> tuple[str, list[str]]:
    """Remove forbidden/sensitive words and return (sanitized_text, matched_words)."""
    found: list[str] = []
    result = text
    for w in forbidden_words:
        if w and w in result:
            found.append(w)
            result = result.replace(w, "")
    return result.strip(), found


def _build_endpoint(base_url: str, suffix: str) -> str:
    url = base_url.strip().rstrip("/")
    if url.endswith(suffix):
        return url
    return f"{url}{suffix}"


def _auth_headers(engine: EngineProfile) -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    if engine.api_key:
        headers["Authorization"] = f"Bearer {engine.api_key}"
    headers.update(engine.extra_headers or {})
    return headers


def _extract_json_block(text: str) -> dict:
    """Parse JSON object from raw LLM output (handles ```json fences and prose wrappers)."""
    text = text.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    m = re.search(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", text)
    if m:
        return json.loads(m.group(1))
    m2 = re.search(r"(\{[\s\S]*\})", text)
    if m2:
        return json.loads(m2.group(1))
    raise ValueError(f"模型未返回有效 JSON：{text[:300]}")


def call_text_llm(
    engine: EngineProfile,
    system_prompt: str,
    user_prompt: str,
    temperature: float = 0.8,
) -> str:
    """Call any OpenAI-compatible Chat Completions endpoint."""
    endpoint = _build_endpoint(engine.base_url, "/chat/completions")
    payload = {
        "model": engine.model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": temperature,
    }
    with httpx.Client(timeout=engine.timeout_sec) as client:
        resp = client.post(endpoint, headers=_auth_headers(engine), json=payload)
        if resp.status_code >= 400:
            raise RuntimeError(
                f"文字模型调用失败 (HTTP {resp.status_code}): {resp.text[:400]}"
            )
        data = resp.json()
    choices = data.get("choices") or []
    if not choices:
        raise RuntimeError(f"文字模型返回为空：{str(data)[:300]}")
    content = choices[0].get("message", {}).get("content", "")
    if isinstance(content, list):
        content = "".join(
            part.get("text", "") for part in content if isinstance(part, dict)
        )
    return str(content).strip()


def _decode_image_from_chat_content(content: str, timeout_sec: int) -> bytes:
    """Extract base64 or URL image from a chat-completion image response."""
    b64_match = re.search(r"data:image/[a-zA-Z0-9+.-]+;base64,([A-Za-z0-9+/=\s]+)", content)
    if b64_match:
        return base64.b64decode(re.sub(r"\s+", "", b64_match.group(1)))

    url_match = re.search(r"https?://[^\s)\"'>]+", content)
    if url_match:
        img_url = url_match.group(0)
        with httpx.Client(timeout=timeout_sec, follow_redirects=True) as client:
            r = client.get(img_url)
            r.raise_for_status()
            return r.content

    raise RuntimeError(f"未能从聊天出图返回中提取图片数据：{content[:300]}")


def call_image_gen(
    engine: EngineProfile,
    prompt: str,
    output_bg_path: str,
) -> Path:
    """Generate a poster background image using an OpenAI-compatible Images or Chat-Image API."""
    headers = _auth_headers(engine)
    out = Path(output_bg_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    if engine.provider_type == "openai-chat-image":
        endpoint = _build_endpoint(engine.base_url, "/chat/completions")
        payload = {
            "model": engine.model,
            "messages": [{"role": "user", "content": prompt}],
        }
        with httpx.Client(timeout=engine.timeout_sec) as client:
            resp = client.post(endpoint, headers=headers, json=payload)
            if resp.status_code >= 400:
                raise RuntimeError(
                    f"出图引擎调用失败 (HTTP {resp.status_code}): {resp.text[:400]}"
                )
            data = resp.json()
        msg = (data.get("choices") or [{}])[0].get("message", {})
        # Some providers put images in message.images or message.content
        raw_content = msg.get("content", "")
        if isinstance(raw_content, list):
            parts = []
            for item in raw_content:
                if isinstance(item, dict):
                    if item.get("type") == "image_url":
                        parts.append(item.get("image_url", {}).get("url", ""))
                    elif "text" in item:
                        parts.append(str(item["text"]))
            raw_content = "\n".join(parts)
        img_bytes = _decode_image_from_chat_content(str(raw_content), engine.timeout_sec)
        out.write_bytes(img_bytes)
        return out

    # Standard OpenAI-compatible /images/generations
    endpoint = _build_endpoint(engine.base_url, "/images/generations")
    payload = {
        "model": engine.model,
        "prompt": prompt,
        "n": 1,
        "size": engine.image_size or "1024x1536",
        "response_format": "b64_json",
    }
    with httpx.Client(timeout=engine.timeout_sec, follow_redirects=True) as client:
        resp = client.post(endpoint, headers=headers, json=payload)
        # Some OpenAI-compatible relays do not support `response_format`
        if resp.status_code == 400 and "response_format" in resp.text:
            payload.pop("response_format", None)
            resp = client.post(endpoint, headers=headers, json=payload)

        if resp.status_code >= 400:
            raise RuntimeError(
                f"出图引擎调用失败 (HTTP {resp.status_code}): {resp.text[:400]}"
            )
        data = resp.json()
        items = data.get("data") or []
        if not items:
            raise RuntimeError(f"出图引擎未返回图片数据：{str(data)[:300]}")

        first = items[0]
        if first.get("b64_json"):
            img_bytes = base64.b64decode(first["b64_json"])
        elif first.get("url"):
            dl = client.get(first["url"])
            dl.raise_for_status()
            img_bytes = dl.content
        else:
            raise RuntimeError(f"出图返回格式不支持：{str(first)[:300]}")

    out.write_bytes(img_bytes)
    return out


def test_engine_connection(engine: EngineProfile) -> dict:
    """Verify API connectivity and credentials for a text or image engine."""
    t0 = time.perf_counter()
    try:
        if engine.kind == "text":
            reply = call_text_llm(
                engine,
                system_prompt="You are a connectivity probe.",
                user_prompt="Reply with OK only.",
                temperature=0.0,
            )
            ms = int((time.perf_counter() - t0) * 1000)
            return {
                "ok": True,
                "engine_id": engine.id,
                "name": engine.name,
                "kind": engine.kind,
                "latency_ms": ms,
                "message": f"连接成功，模型回复：{reply[:60]}",
            }

        # For image engines: probe GET /models first so we don't waste paid image credits
        models_url = _build_endpoint(engine.base_url, "/models")
        with httpx.Client(timeout=min(20, engine.timeout_sec)) as client:
            resp = client.get(models_url, headers=_auth_headers(engine))
            ms = int((time.perf_counter() - t0) * 1000)
            if resp.status_code < 400:
                return {
                    "ok": True,
                    "engine_id": engine.id,
                    "name": engine.name,
                    "kind": engine.kind,
                    "latency_ms": ms,
                    "message": f"接口鉴权通过 (HTTP {resp.status_code})，已就绪",
                }
            if resp.status_code in {401, 403}:
                return {
                    "ok": False,
                    "engine_id": engine.id,
                    "name": engine.name,
                    "kind": engine.kind,
                    "latency_ms": ms,
                    "message": f"鉴权失败 (HTTP {resp.status_code})，请检查 API Key",
                }
            return {
                "ok": False,
                "engine_id": engine.id,
                "name": engine.name,
                "kind": engine.kind,
                "latency_ms": ms,
                "message": f"接口返回异常 (HTTP {resp.status_code}): {resp.text[:200]}",
            }
    except Exception as exc:
        ms = int((time.perf_counter() - t0) * 1000)
        return {
            "ok": False,
            "engine_id": engine.id,
            "name": engine.name,
            "kind": engine.kind,
            "latency_ms": ms,
            "message": f"连接失败：{exc}",
        }


test_engine_connection.__test__ = False  # type: ignore[attr-defined]


def run_drama_renewal(
    original_name: str,
    episode_count: int,
    target_dir: str,
    store: ConfigStore,
    text_engine: Optional[EngineProfile] = None,
    image_engine: Optional[EngineProfile] = None,
    on_log: Optional[Callable[[str], None]] = None,
) -> RenewalResult:
    """Execute full AI renewal for one drama: new title, synopsis, AI poster background, composited JPEG."""
    log = on_log or (lambda _m: None)
    prompts: PromptConfig = store.load_prompts()
    forbidden = store.load_forbidden_words()

    t_eng = text_engine or store.get_active_engine("text")
    i_eng = image_engine or store.get_active_engine("image")

    if not t_eng:
        raise RuntimeError("未配置文字模型引擎，请先在「AI 引擎管理」中添加并设为当前。")

    # 1. Generate new title & synopsis
    log(f"正在调用文字模型 [{t_eng.name}] 生成新剧名与简介...")
    user_msg = prompts.title_synopsis_user.format(
        original_name=original_name,
        episode_count=episode_count,
        forbidden_words="、".join(forbidden) if forbidden else "无",
    )
    raw_reply = call_text_llm(t_eng, prompts.title_synopsis_system, user_msg)
    parsed = _extract_json_block(raw_reply)

    new_title_raw = str(parsed.get("new_title") or original_name)
    synopsis_raw = str(parsed.get("synopsis") or "")

    filtered_words: list[str] = []
    new_title_clean, fw1 = filter_forbidden_words(new_title_raw, forbidden)
    synopsis_clean, fw2 = filter_forbidden_words(synopsis_raw, forbidden)
    filtered_words.extend(fw1)
    filtered_words.extend(fw2)

    new_title = sanitize_filename(new_title_clean or original_name)
    log(f"新剧名生成完成：{original_name} → {new_title}")

    # 2. Generate poster prompt
    log(f"正在调用文字模型 [{t_eng.name}] 编写海报底图提示词...")
    poster_user = prompts.poster_prompt_user.format(
        new_title=new_title,
        synopsis=synopsis_clean or original_name,
    )
    poster_prompt = call_text_llm(
        t_eng, prompts.poster_prompt_system, poster_user, temperature=0.7
    )

    out_dir = Path(target_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    raw_bg_path = ""

    # 3. Call image generation engine if configured
    if i_eng:
        log(f"正在调用出图引擎 [{i_eng.name}] 生成海报底图...")
        bg_file = out_dir / f"{new_title}_底图.png"
        call_image_gen(i_eng, poster_prompt, str(bg_file))
        raw_bg_path = str(bg_file)
    else:
        log("未配置出图引擎，将使用内置电影渐变底图合成海报。")

    # 4. Compose final poster JPEG with Chinese title typography
    poster_file = out_dir / f"{new_title}.jpg"
    compose_poster(
        title=new_title,
        output_path=str(poster_file),
        bg_image_path=raw_bg_path or None,
    )
    log(f"新海报已合成：{poster_file.name}")

    # 5. Save metadata & human-readable text summary
    meta_file = out_dir / "renewal.json"
    result = RenewalResult(
        original_name=original_name,
        new_title=new_title,
        synopsis=synopsis_clean,
        poster_prompt=poster_prompt,
        poster_path=str(poster_file),
        raw_bg_path=raw_bg_path,
        metadata_path=str(meta_file),
        filtered_words=list(dict.fromkeys(filtered_words)),
    )
    meta_file.write_text(result.model_dump_json(indent=2), encoding="utf-8")

    txt_file = out_dir / "剧名与简介.txt"
    txt_file.write_text(
        f"原剧名：{original_name}\n"
        f"新剧名：{new_title}\n\n"
        f"简介：\n{synopsis_clean}\n\n"
        f"海报提示词：\n{poster_prompt}\n",
        encoding="utf-8",
    )
    return result
