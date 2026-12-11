"""A small Outline API client. Standard library only.

* Every call is ``POST /api/<method>`` with a JSON body and a bearer token.
* Redirects are never followed: urllib would replay the ``Authorization``
  header to wherever a redirect points, including another host.
* Reads are retried on rate limits, gateway errors and dropped connections.
  Writes are retried only on a rate limit (the server rejected the request, so
  nothing happened); any other write failure is reported as "may or may not have
  been applied", never retried blindly.
* A failure is always an exception, never an empty result, and the token never
  appears in an error message.
"""
from __future__ import annotations

import json
import random
import ssl
import time
import urllib.error
import urllib.request
from typing import Any, Dict, Iterator, List, Optional

VERSION = "2.2.0"
_MAX_RESPONSE = 32 * 1024 * 1024
_RETRY_STATUS = (429, 502, 503, 504)
_ATTEMPTS = 4


class OutlineError(Exception):
    """An API call failed. ``status`` is the HTTP status (0 = no response)."""

    def __init__(self, message: str, status: int = 0, code: str = "", maybe_applied: bool = False):
        super().__init__(message)
        self.status = status
        self.code = code
        self.maybe_applied = maybe_applied


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        raise urllib.error.HTTPError(
            req.full_url, code,
            f"the server redirected to {newurl}; set the url setting to the final address "
            "(redirects are not followed so the API token cannot leak)",
            headers, fp,
        )


class OutlineClient:
    def __init__(self, url: str, token: str, *, timeout: float = 30.0, ca_file: Optional[str] = None,
                 sleep=None):
        self.url = url.rstrip("/")
        self._token = token
        self.timeout = timeout
        self._sleep = sleep or (lambda seconds: time.sleep(seconds))
        context = ssl.create_default_context(cafile=ca_file) if ca_file else ssl.create_default_context()
        self._opener = urllib.request.build_opener(_NoRedirect(), urllib.request.HTTPSHandler(context=context))

    def _redact(self, text: str) -> str:
        # Real API keys are long; masking a very short value would garble every message.
        return text.replace(self._token, "***") if len(self._token) >= 8 else text

    def call(self, method: str, body: Optional[Dict[str, Any]] = None, *, write: bool = False) -> Dict[str, Any]:
        payload = json.dumps(body or {}).encode("utf-8")
        last: Optional[OutlineError] = None
        for attempt in range(_ATTEMPTS):
            try:
                return self._once(method, payload)
            except OutlineError as exc:
                last = exc
                retryable = exc.status in _RETRY_STATUS or exc.status == 0
                if write and exc.status != 429:
                    if exc.status == 0 or exc.status >= 500:
                        exc.maybe_applied = True
                        exc.args = (f"{exc} -- the change may or may not have been applied; "
                                    "check before trying again",)
                    raise
                if not retryable or attempt == _ATTEMPTS - 1:
                    raise
                delay = getattr(exc, "retry_after", None) or min(8.0, 0.5 * 2 ** attempt)
                self._sleep(delay + random.uniform(0, 0.25))
        raise last  # pragma: no cover

    def _once(self, method: str, payload: bytes) -> Dict[str, Any]:
        request = urllib.request.Request(
            f"{self.url}/api/{method}",
            data=payload,
            method="POST",
            headers={
                "Authorization": f"Bearer {self._token}",
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": f"hermes-outline/{VERSION}",
            },
        )
        try:
            with self._opener.open(request, timeout=self.timeout) as response:
                raw = response.read(_MAX_RESPONSE + 1)
        except urllib.error.HTTPError as exc:
            raise self._http_error(method, exc) from None
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise OutlineError(self._redact(f"{method}: cannot reach {self.url}: {reason}")) from None
        if len(raw) > _MAX_RESPONSE:
            raise OutlineError(f"{method}: the response is larger than {_MAX_RESPONSE // 1024 // 1024} MB")
        try:
            data = json.loads(raw.decode("utf-8"))
        except ValueError:
            raise OutlineError(f"{method}: the server did not return JSON (is the url setting right?)", 200) from None
        if not isinstance(data, dict) or data.get("ok") is False:
            msg = data.get("message") if isinstance(data, dict) else ""
            raise OutlineError(self._redact(f"{method}: {msg or 'request failed'}"), 200)
        return data

    def _http_error(self, method: str, exc: urllib.error.HTTPError) -> OutlineError:
        code, message = "", ""
        try:
            body = json.loads(exc.read(64 * 1024).decode("utf-8", "replace"))
            code, message = str(body.get("error") or ""), str(body.get("message") or "")
        except Exception:
            message = str(exc.reason or "")
        hint = {
            401: " (the API token is invalid or expired)",
            403: " (the token's user may not do this, or its scope does not allow this method)",
            404: " (not found, or not visible to this user)",
            409: " (the document changed since you read it)",
            429: " (rate limited)",
        }.get(exc.code, "")
        err = OutlineError(self._redact(f"{method}: HTTP {exc.code} {message or exc.reason}{hint}"),
                           exc.code, code)
        retry_after = exc.headers.get("Retry-After") if exc.headers else None
        if retry_after:
            try:
                err.retry_after = min(30.0, float(retry_after))  # type: ignore[attr-defined]
            except ValueError:
                pass
        return err

    def pages(self, method: str, body: Optional[Dict[str, Any]] = None, *, limit: int = 100,
              max_items: int = 5_000) -> Iterator[Dict[str, Any]]:
        """Every item of a paginated list call (offset/limit)."""
        offset, seen = 0, 0
        while True:
            data = self.call(method, {**(body or {}), "limit": limit, "offset": offset})
            items: List[Dict[str, Any]] = data.get("data") or []
            for item in items:
                yield item
                seen += 1
                if seen >= max_items:
                    return
            if len(items) < limit:
                return
            offset += limit
