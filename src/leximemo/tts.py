"""MiniMax 语音合成（T2A v2）客户端。"""
from __future__ import annotations

import hashlib
import json
import os
import urllib.error
import urllib.request
from typing import Optional, Protocol

from .llm import DEFAULT_BASE_URL, load_dotenv

DEFAULT_TTS_MODEL = "speech-2.8-turbo"
DEFAULT_TTS_VOICE = "English_captivating_female1"


class AudioCacheProtocol(Protocol):
    def audio_get(self, key: str) -> Optional[bytes]: ...
    def audio_set(self, key: str, data: bytes, content_type: str) -> None: ...


class TTSError(RuntimeError):
    pass


class MiniMaxTTS:
    def __init__(
        self,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        voice: Optional[str] = None,
        timeout: Optional[float] = None,
        cache: Optional[AudioCacheProtocol] = None,
        dotenv_path: str = ".env",
    ):
        load_dotenv(dotenv_path)
        self.api_key = api_key or os.getenv("MINIMAX_API_KEY", "")
        self.base_url = (base_url or os.getenv("MINIMAX_BASE_URL", DEFAULT_BASE_URL)).rstrip("/")
        self.model = model or os.getenv("MINIMAX_TTS_MODEL", DEFAULT_TTS_MODEL)
        self.voice = voice or os.getenv("MINIMAX_TTS_VOICE", DEFAULT_TTS_VOICE)
        self.timeout = float(timeout or os.getenv("MINIMAX_TIMEOUT", "30"))
        self.cache = cache

    @property
    def available(self) -> bool:
        return bool(self.api_key)

    def synthesize(self, text: str, refresh: bool = False) -> bytes:
        """把文本合成为 MP3 字节；结果写入音频缓存避免重复计费。"""
        text = (text or "").strip()
        if not text:
            raise TTSError("待合成文本为空")
        key = hashlib.sha256(
            f"tts:v2:{self.model}:{self.voice}:English:{text}".encode("utf-8")
        ).hexdigest()
        if not refresh and self.cache:
            cached = self.cache.audio_get(key)
            if cached:
                return cached
        if not self.available:
            raise TTSError("未配置 MINIMAX_API_KEY，无法合成发音")

        payload = {
            "model": self.model,
            "text": text,
            "stream": False,
            "output_format": "hex",
            "language_boost": "English",
            "voice_setting": {
                "voice_id": self.voice,
                "speed": 0.95,
                "vol": 1,
                "pitch": 0,
            },
            "audio_setting": {
                "sample_rate": 32000,
                "bitrate": 128000,
                "format": "mp3",
                "channel": 1,
            },
        }
        req = urllib.request.Request(
            self.base_url + "/t2a_v2",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json; charset=utf-8",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                obj = json.loads(resp.read().decode("utf-8", errors="replace"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:200]
            raise TTSError(f"MiniMax TTS HTTP {exc.code}: {detail}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise TTSError(f"MiniMax TTS 网络错误: {exc}") from exc

        status = (obj.get("base_resp") or {}).get("status_code")
        if status not in (0, None):
            msg = (obj.get("base_resp") or {}).get("status_msg", "")
            raise TTSError(f"MiniMax TTS 失败: {status} {msg}")
        audio_hex = (obj.get("data") or {}).get("audio") or ""
        if not audio_hex:
            raise TTSError("MiniMax TTS 未返回音频数据")
        try:
            audio = bytes.fromhex(audio_hex)
        except ValueError as exc:
            raise TTSError("音频数据不是合法的 hex 编码") from exc
        if self.cache:
            self.cache.audio_set(key, audio, "audio/mpeg")
        return audio
