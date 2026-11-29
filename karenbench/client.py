"""Minimal OpenAI-compatible chat client (stdlib only)."""
import json, os, time, urllib.request, urllib.error


class Endpoint:
    def __init__(self, base_url=None, api_key_env=None, timeout=300):
        if not base_url:
            raise ValueError("base_url is required (flag or KB_BASE_URL env var)")
        self.base_url = base_url.rstrip("/")
        self.api_key_env = api_key_env
        self.timeout = timeout

    def _headers(self):
        h = {"Content-Type": "application/json"}
        if self.api_key_env:
            key = os.environ.get(self.api_key_env)
            if not key:
                raise RuntimeError(f"env var {self.api_key_env} is not set")
            h["Authorization"] = "Bearer " + key  # never logged or stored
        return h

    def _request(self, path, payload=None):
        data = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(self.base_url + path, data=data, headers=self._headers(),
                                     method="POST" if payload is not None else "GET")
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            return json.loads(r.read().decode("utf-8"))

    def list_models(self):
        return [m["id"] for m in self._request("/models").get("data", [])]

    def chat(self, model, messages, temperature=0.2, max_tokens=1024, retries=3, extra=None):
        payload = {"model": model, "messages": messages, "temperature": temperature,
                   "max_tokens": max_tokens, "stream": False}
        path = "/chat/completions"
        if extra:
            payload.update(extra)
        last = None
        for attempt in range(retries):
            try:
                t0 = time.time()
                resp = self._request(path, payload)
                choice = resp["choices"][0]
                text = (choice.get("message") or {}).get("content") or ""
                fin, usage = choice.get("finish_reason"), resp.get("usage")
                return {"text": text, "finish_reason": fin, "usage": usage, "latency_s": round(time.time() - t0, 2)}
            except urllib.error.HTTPError as e:
                body = e.read().decode("utf-8", "replace")
                last = f"HTTP {e.code}: {body[:300]}"
                if e.code == 400:  # some newer models reject max_tokens / temperature: adapt once and retry
                    if "max_completion_tokens" in body and "max_tokens" in payload:
                        payload["max_completion_tokens"] = payload.pop("max_tokens"); continue
                    if "temperature" in body and "temperature" in payload:
                        payload.pop("temperature"); continue
                if e.code not in (408, 429, 500, 502, 503, 504):
                    break
            except Exception as e:  # network, timeout, bad json
                last = f"{type(e).__name__}: {e}"
            time.sleep(2 ** attempt)
        raise RuntimeError(last)
