from __future__ import annotations

import json
import os
import time
from typing import Any, Dict, Optional

import requests
from requests import Response

OPENAI_API_BASE = os.environ.get("OPENAI_API_BASE", "https://api.openai.com").rstrip("/")
OPENAI_MODEL = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")


class OpenAIError(RuntimeError):
    pass


def _safe_json(resp: Response) -> Dict[str, Any]:
    try:
        return resp.json()
    except Exception:
        return {}


def _extract_text_from_responses(resp_json: Dict[str, Any]) -> str:
    """
    Extract assistant text from Responses API response.
    """
    # Some responses include output_text convenience field
    if isinstance(resp_json.get("output_text"), str) and resp_json["output_text"].strip():
        return resp_json["output_text"]

    output = resp_json.get("output") or []
    for item in output:
        for c in (item.get("content") or []):
            # typical: {"type":"output_text","text":"..."}
            if c.get("type") == "output_text" and isinstance(c.get("text"), str):
                return c["text"]
            # fallback variants
            if isinstance(c.get("text"), dict) and isinstance(c["text"].get("value"), str):
                return c["text"]["value"]
            if isinstance(c.get("value"), str):
                return c["value"]

    raise OpenAIError(f"Could not extract text from Responses API response. keys={list(resp_json.keys())}")


def call_signal_json(
    *,
    api_key: str,
    prompt: str,
    model: Optional[str] = None,
    timeout_sec: int = 60,
    max_retries: int = 6,
) -> Dict[str, Any]:
    """
    Calls OpenAI Responses API and forces strict JSON schema output:
      {"relevant": boolean}

    Returns parsed JSON dict.

    On failure, raises OpenAIError with real details (status / body / exception).
    """
    url = f"{OPENAI_API_BASE}/v1/responses"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    body = {
        "model": model or OPENAI_MODEL,
        "input": prompt,
        "temperature": 0,
        # Structured outputs for Responses API:
        "text": {
            "format": {
                "type": "json_schema",
                "name": "signal_v1",
                "strict": True,
                "schema": {
                     "type": "object",
                     "additionalProperties": False,
                     "properties": {
                             "relevant": {"type": "boolean"},
                             "reason": {
                                  "type": "string",
                                  "minLength": 1,
                                  "maxLength": 220
                             },
                     },
                "required": ["relevant", "reason"],
},

            }
        },
    }

    last_err: Optional[str] = None
    backoff = 2.0

    for attempt in range(1, max_retries + 1):
        try:
            resp = requests.post(url, headers=headers, json=body, timeout=timeout_sec)

            # ---- 200 OK ----
            if resp.ok:
                resp_json = resp.json()
                text = _extract_text_from_responses(resp_json)

                try:
                    out = json.loads(text)
                except Exception as e:
                    raise OpenAIError(f"JSON parse failed: {e}. text={text[:300]!r}")

                if not isinstance(out, dict) or "relevant" not in out:
                    raise OpenAIError(f"Unexpected JSON payload: {out}")

                return out

            # ---- Error handling ----
            status = resp.status_code
            data = _safe_json(resp)
            body_preview = (resp.text or "")[:600]

            # 401/403 are hard failures (bad key / org / permissions)
            if status in (401, 403):
                msg = (data.get("error") or {}).get("message") or body_preview
                raise OpenAIError(f"Auth error {status}: {msg}")

            # 429 rate limit: respect retry_after if present
            if status == 429:
                retry_after = 5
                try:
                    retry_after = int((data.get("error") or {}).get("retry_after", retry_after))
                except Exception:
                    pass
                last_err = f"429 rate limited; retry_after={retry_after}; body={body_preview}"
                time.sleep(min(120, retry_after + 1))
                continue

            # 5xx: retry with backoff
            if 500 <= status < 600:
                last_err = f"{status} server error; body={body_preview}"
                time.sleep(min(30, backoff))
                backoff *= 2
                continue

            # other 4xx: do not retry
            msg = (data.get("error") or {}).get("message") or body_preview
            raise OpenAIError(f"OpenAI error {status}: {msg}")

        except OpenAIError:
            raise
        except Exception as e:
            # network / SSL / proxy / DNS errors
            last_err = f"Request exception: {type(e).__name__}: {e}"
            time.sleep(min(30, backoff))
            backoff *= 2

    raise OpenAIError(f"OpenAI call failed after retries: {last_err}")
