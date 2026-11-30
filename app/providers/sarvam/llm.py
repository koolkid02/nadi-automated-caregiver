"""Sarvam-105B behind the LLMProvider Protocol: strict-JSON classification over POST /v1/chat/completions (D-13).

Only app/providers/registry.py builds this, and always inside app.privacy.ScrubbedLLM. It never logs the request
body or the model's content (threat T-02-24); failures carry a status code or an exception type name only.
"""

import json
from collections.abc import Sequence
from typing import Any

from app.providers.base import ProviderUnavailable
from app.providers.sarvam.adapters import _SarvamBase
from app.providers.sarvam.client import json_body

CHAT_PATH = "/v1/chat/completions"
MODEL = "sarvam-105b"
MAX_TOKENS = 512
TEMPERATURE = 0.1
SCHEMA_NAME = "setup_correction"


class SarvamLLM(_SarvamBase):
    name = "sarvam-105b"
    live = True

    async def classify_json(
        self,
        *,
        system: str,
        text: str,
        schema: dict[str, Any],
        redact: Sequence[str] = (),
        max_tokens: int | None = None,
    ) -> dict[str, Any]:
        # `redact` is the ScrubbedLLM's business; this adapter only ever receives already-scrubbed text.
        body = {
            "model": MODEL,
            "temperature": TEMPERATURE,
            "reasoning_effort": None,  # thinking off: lower latency, and no reasoning tokens eating max_tokens
            "max_tokens": MAX_TOKENS if max_tokens is None else min(max_tokens, MAX_TOKENS),
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": text},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": SCHEMA_NAME, "strict": True, "schema": schema},
            },
        }
        # The client sends api-subscription-key; the docs also list a Bearer header, so both go out.
        async with self._client() as client:
            response = await client.request(
                "POST",
                CHAT_PATH,
                json=body,
                headers={"Authorization": f"Bearer {self._key}"},
                retry_server_errors=False,
            )
        data = json_body(response)
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise ProviderUnavailable("the model returned no message") from None
        if not isinstance(content, str) or not content.strip():
            raise ProviderUnavailable("the model returned empty content")
        try:
            result = json.loads(content)
        except ValueError:
            raise ProviderUnavailable("the model did not return JSON") from None
        if not isinstance(result, dict):
            raise ProviderUnavailable("the model did not return a JSON object")
        return result
