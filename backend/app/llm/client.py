"""Block: call the language model, safely.

Spec
----
ModelClient(api_key, model, timeout_seconds, base_url=OPENROUTER_URL)
  complete(messages, response_schema) -> dict

Input:  chat `messages` ([{"role": "system"|"user", "content": "..."}]) and a
        JSON Schema the answer must match.
Output: the parsed JSON object the model returned.

Rules:
- OpenRouter speaks the OpenAI chat-completions API: POST
  {base_url}/chat/completions with "Authorization: Bearer <key>".
  The key is OPENROUTER_API_KEY and the model is FURSAH_MODEL in the process environment
  (settings.openrouter_api_key, settings.model). Never log or print the key.
- Every call has a time limit (timeout_seconds) -> ModelTimeoutError.
- HTTP 401 -> ModelKeyRejectedError (retrying cannot help).
- HTTP 429 -> ModelRateLimitedError; 5xx or a network error -> retry at most
  twice with a short wait, then ModelExecutionError.
- Answer that is not JSON, or JSON that does not match response_schema
  -> InvalidModelOutputError.
- All errors are in infrastructure/errors.py; their messages are already
  written for users.

Check: checks/test_llm_client.py runs your client against a small local fake
server, so it needs no key and no network.
"""
from __future__ import annotations

import json
import time

import httpx
from ..infrastructure.errors import (InvalidModelOutputError, ModelExecutionError,
    ModelKeyRejectedError, ModelRateLimitedError, ModelTimeoutError)

OPENROUTER_URL = "https://openrouter.ai/api/v1"


class ModelClient:
    def __init__(self, api_key: str, model: str, timeout_seconds: float, base_url: str = OPENROUTER_URL) -> None:
        self.api_key = api_key
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.base_url = base_url.rstrip("/")

    def complete(self, messages: list[dict], response_schema: dict) -> dict:
        for attempt in range(3):
            try:
                response = httpx.post(f"{self.base_url}/chat/completions", headers={
                    "Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
                    json={"model": self.model, "messages": messages,
                          "response_format": {"type": "json_object"}}, timeout=self.timeout_seconds)
                if response.status_code == 401: raise ModelKeyRejectedError()
                if response.status_code == 429: raise ModelRateLimitedError(retry_after=1)
                if response.status_code >= 500:
                    if attempt < 2: time.sleep(0.1 * (2 ** attempt)); continue
                    raise ModelExecutionError("Provider error")
                response.raise_for_status()
                content = response.json()["choices"][0]["message"]["content"]
                data = json.loads(content)
                if not isinstance(data, dict) or not _matches_schema(data, response_schema):
                    raise InvalidModelOutputError("Model response does not match the requested schema")
                return data
            except (ModelKeyRejectedError, ModelRateLimitedError): raise
            except httpx.TimeoutException as exc: raise ModelTimeoutError() from exc
            except (httpx.HTTPError, KeyError, IndexError, ValueError, TypeError) as exc:
                if isinstance(exc, (json.JSONDecodeError,)):
                    raise InvalidModelOutputError("Model did not return valid JSON") from exc
                if attempt < 2 and isinstance(exc, httpx.HTTPError):
                    time.sleep(0.1 * (2 ** attempt)); continue
                if isinstance(exc, httpx.HTTPError): raise ModelExecutionError() from exc
                raise InvalidModelOutputError("Model returned an invalid response") from exc
        raise ModelExecutionError()


def _matches_schema(data: dict, schema: dict) -> bool:
    if schema.get("type") == "object":
        props = schema.get("properties", {})
        if any(k not in data for k in schema.get("required", [])): return False
        if schema.get("additionalProperties") is False and set(data) - set(props): return False
        for key, value in data.items():
            expected = props.get(key, {}).get("type")
            if expected == "string" and not isinstance(value, str): return False
            if expected == "integer" and (not isinstance(value, int) or isinstance(value, bool)): return False
            if expected == "number" and (not isinstance(value, (int, float)) or isinstance(value, bool)): return False
            if expected == "array" and not isinstance(value, list): return False
            if expected == "boolean" and not isinstance(value, bool): return False
        return True
    return True
