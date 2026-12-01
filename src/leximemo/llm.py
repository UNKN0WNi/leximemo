"""MiniMax LLM 客户端：OpenAI 兼容协议，仅依赖标准库。"""
from __future__ import annotations

import hashlib
import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Protocol

from .prompts import (
    enrich_messages,
    fallback_enrich,
    fallback_grade,
    grade_messages,
)

DEFAULT_BASE_URL = "https://api.minimax.cn/v1"
DEFAULT_MODEL = "MiniMax-M3.1-Flash"


class LLMError(RuntimeError):
    pass


class CacheProtocol(Protocol):
    def cache_get(self, key: str) -> Optional[str]: ...
    def cache_set(self, key: str, value: str) -> None: ...


def load_dotenv(path: str = ".env") -> None:
    """极简 dotenv：只填未设置的环境变量，避免覆盖 shell 里的值。"""
    p = Path(path)
    if not p.exists():
        return
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def _parse_json_object(text: str) -> Dict[str, Any]:
    text = (text or "").strip()
    if text.startswith("```"):
        text = text.split("```", 2)[1]
        if text.lstrip().startswith("json"):
            text = text.lstrip()[4:]
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise LLMError("响应中未找到 JSON 对象")
    data = json.loads(text[start : end + 1])
    if not isinstance(data, dict):
        raise LLMError("响应 JSON 不是对象")
    return data


class MiniMaxClient:
    def __init__(
        self,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        max_tokens: Optional[int] = None,
        timeout: Optional[float] = None,
        reasoning_effort: Optional[str] = None,
        cache: Optional[CacheProtocol] = None,
        dotenv_path: str = ".env",
    ):
        load_dotenv(dotenv_path)
        self.api_key = api_key or os.getenv("MINIMAX_API_KEY", "")
        self.base_url = (base_url or os.getenv("MINIMAX_BASE_URL", DEFAULT_BASE_URL)).rstrip("/")
        self.model = model or os.getenv("MINIMAX_MODEL", DEFAULT_MODEL)
        self.max_tokens = int(max_tokens or os.getenv("MINIMAX_MAX_TOKENS", "2048"))
        self.timeout = float(timeout or os.getenv("MINIMAX_TIMEOUT", "30"))
        self.reasoning_effort = reasoning_effort or os.getenv("MINIMAX_REASONING_EFFORT", "")
        self.cache = cache

    @property
    def available(self) -> bool:
        return bool(self.api_key)

    def _post(self, messages: List[Dict[str, str]]) -> str:
        if not self.available:
            raise LLMError("未配置 MINIMAX_API_KEY，处于离线模式")
        payload: Dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "max_tokens": self.max_tokens,
            "response_format": {"type": "json_object"},
        }
        if self.reasoning_effort:
            payload["reasoning_effort"] = self.reasoning_effort
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        url = self.base_url + "/chat/completions"
        req = urllib.request.Request(
            url,
            data=body,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json; charset=utf-8",
            },
            method="POST",
        )
        for attempt in range(2):
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    raw = resp.read().decode("utf-8", errors="replace")
                obj = json.loads(raw)
                content = obj["choices"][0]["message"].get("content") or ""
                if not content.strip():
                    raise LLMError("模型返回内容为空（可能是思考未结束，请增大 max_tokens）")
                return content
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", errors="replace")[:200]
                if exc.code in (429, 500, 502, 503, 504) and attempt == 0:
                    time.sleep(1)
                    continue
                raise LLMError(f"MiniMax HTTP {exc.code}: {detail}") from exc
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                if attempt == 0:
                    time.sleep(1)
                    continue
                raise LLMError(f"MiniMax 网络错误: {exc}") from exc
        raise LLMError("MiniMax 请求失败")

    def enrich(self, term: str, meaning: str, phonetic: str = "", refresh: bool = False) -> Dict[str, Any]:
        """生成例句/助记/易混词；失败或离线时返回确定性兜底内容。"""
        key = hashlib.sha256(f"enrich:v1:{term}:{meaning}".encode("utf-8")).hexdigest()
        if not refresh and self.cache:
            cached = self.cache.cache_get(key)
            if cached:
                try:
                    return json.loads(cached)
                except ValueError:
                    pass
        if not self.available:
            return fallback_enrich(term, meaning)
        try:
            data = _parse_json_object(self._post(enrich_messages(term, meaning, phonetic)))
        except (LLMError, ValueError, KeyError):
            return fallback_enrich(term, meaning)
        data.setdefault("sentence", "")
        data.setdefault("translation", "")
        data.setdefault("mnemonic", "")
        data.setdefault("collocations", [])
        data.setdefault("confusable", [])
        if self.cache:
            self.cache.cache_set(key, json.dumps(data, ensure_ascii=False))
        return data

    def grade_answer(
        self,
        term: str,
        meaning: str,
        user_answer: str,
        context: str = "",
    ) -> Dict[str, Any]:
        """对用户回忆做细粒度评分，结果回流调度器。"""
        if not self.available:
            return fallback_grade()
        try:
            data = _parse_json_object(
                self._post(grade_messages(term, meaning, user_answer, context))
            )
            correctness = float(data.get("correctness", 0.7))
            confusion = float(data.get("confusion", 0.0))
            return {
                "correctness": max(0.0, min(1.0, correctness)),
                "confusion": max(0.0, min(1.0, confusion)),
                "hint": str(data.get("hint", "")),
                "offline": False,
            }
        except (LLMError, ValueError, KeyError, TypeError):
            return fallback_grade()
