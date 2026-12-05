#!/usr/bin/env python3
"""
Hermes REST Client - Python SDK for the Hermes Agent REST API.

Standalone helper (stdlib only). It registers no tool and nothing imports it at runtime.
"""

import json
import os
import urllib.error
import urllib.request
from typing import Any, Dict, Iterator, List, Optional


class HermesClient:
    """Python client for the Hermes Agent REST API."""

    def __init__(
        self,
        base_url: str = "http://localhost:8642",
        api_key: Optional[str] = None,
        timeout: float = 60.0,
    ):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key or os.getenv("HERMES_API_KEY", "")
        self.timeout = timeout

    def _headers(self) -> Dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        url = f"{self.base_url}{path}"
        data = None
        headers = self._headers()
        if json_data := kwargs.pop("_json", None):
            data = json.dumps(json_data).encode("utf-8")
        if extra_headers := kwargs.pop("_headers", None):
            headers.update(extra_headers)

        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                body = resp.read().decode("utf-8")
                return json.loads(body) if body else {}
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace")
            try:
                return json.loads(body)
            except json.JSONDecodeError:
                return {"error": {"message": body, "type": "http_error", "code": str(e.code)}}
        except urllib.error.URLError as e:
            return {"error": {"message": str(e.reason), "type": "connection_error"}}

    def health(self) -> Dict[str, Any]:
        """Basic health check."""
        return self._request("GET", "/health")

    def list_models(self) -> Dict[str, Any]:
        """List available models."""
        return self._request("GET", "/v1/models")

    @staticmethod
    def _chat_body(
        model: str,
        messages: List[Dict[str, Any]],
        stream: bool,
        temperature: Optional[float],
        max_tokens: Optional[int],
    ) -> Dict[str, Any]:
        body: Dict[str, Any] = {"model": model, "messages": messages, "stream": stream}
        if temperature is not None:
            body["temperature"] = temperature
        if max_tokens is not None:
            body["max_tokens"] = max_tokens
        return body

    def chat_completions(
        self,
        model: str,
        messages: List[Dict[str, Any]],
        stream: bool = False,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        session_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Create a chat completion."""
        body = self._chat_body(model, messages, stream, temperature, max_tokens)
        extra = {"X-Hermes-Session-Id": session_id} if session_id else None
        return self._request("POST", "/v1/chat/completions", _json=body, _headers=extra)

    def chat_completions_stream(
        self,
        model: str,
        messages: List[Dict[str, Any]],
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        session_id: Optional[str] = None,
    ) -> Iterator[str]:
        """Stream chat completion text deltas."""
        body = self._chat_body(model, messages, True, temperature, max_tokens)
        headers = self._headers()
        if session_id:
            headers["X-Hermes-Session-Id"] = session_id
        req = urllib.request.Request(
            f"{self.base_url}/v1/chat/completions",
            data=json.dumps(body).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                for raw in resp:
                    line = raw.decode("utf-8", errors="replace").strip()
                    if not line.startswith("data: "):
                        continue
                    content = line[6:]
                    if content == "[DONE]":
                        return
                    try:
                        delta = json.loads(content).get("choices", [{}])[0].get("delta", {})
                    except json.JSONDecodeError:
                        continue
                    text = delta.get("content", "")
                    if text:
                        yield text
        except urllib.error.HTTPError as e:
            yield f"Error: {e.read().decode('utf-8', errors='replace')}"

    def create_response(
        self,
        model: str,
        input_data: Any,
        instructions: Optional[str] = None,
        stream: bool = False,
    ) -> Dict[str, Any]:
        """Create a response (OpenAI /v1/responses compatible)."""
        body: Dict[str, Any] = {"model": model, "input": input_data, "stream": stream}
        if instructions:
            body["instructions"] = instructions
        return self._request("POST", "/v1/responses", _json=body)

    def get_response(self, response_id: str) -> Dict[str, Any]:
        """Get a response by ID."""
        return self._request("GET", f"/v1/responses/{response_id}")

    def delete_response(self, response_id: str) -> Dict[str, Any]:
        """Delete a response by ID."""
        return self._request("DELETE", f"/v1/responses/{response_id}")

    def create_run(self, **kwargs: Any) -> Dict[str, Any]:
        """Create a run."""
        return self._request("POST", "/v1/runs", _json=kwargs)

    def get_run(self, run_id: str) -> Dict[str, Any]:
        """Get a run by ID."""
        return self._request("GET", f"/v1/runs/{run_id}")

    def stop_run(self, run_id: str) -> Dict[str, Any]:
        """Stop a run."""
        return self._request("POST", f"/v1/runs/{run_id}/stop")
