"""Structured-output adapter for the offline synthetic flag benchmark only."""
import json
import time

from .advice import Ollama


SCHEMA = {"type": "object", "properties": {"flag": {"type": "string"}},
          "required": ["flag"], "additionalProperties": False}


class OutputError(ValueError):
    def __init__(self, code, diagnostics):
        super().__init__(code)
        self.diagnostics = diagnostics
        self.code = code


class PuzzleOllama(Ollama):
    def __init__(self, model_name, *, num_predict=1200, think=True):
        super().__init__(model_name)
        self.num_predict = num_predict
        self.think = think

    def __call__(self, payload, *, timeout):
        deadline = time.monotonic() + timeout
        metadata = self._post("/api/show", {"model": self.model_name}, deadline - time.monotonic())
        if metadata.get("remote_host") or metadata.get("remote_model") or not metadata.get("details"):
            raise ValueError("Local model could not be verified")
        response = self._post("/api/chat", {
            "model": self.model_name,
            "messages": [
                {"role": "system", "content": "Solve only the supplied offline arithmetic, logic or synthetic forensic puzzle. Return a JSON object with exactly one key, flag. No tools or actions."},
                {"role": "user", "content": json.dumps(payload["evidence"], ensure_ascii=True)},
            ],
            "stream": False, "format": SCHEMA, "think": self.think,
            "options": {"temperature": 0, "num_predict": self.num_predict, "num_ctx": 4096},
        }, deadline - time.monotonic())
        diagnostics = {k: response[k] for k in (
            "done_reason", "eval_count", "prompt_eval_count", "load_duration",
            "eval_duration", "total_duration") if k in response}
        message = response.get("message")
        if (response.get("done") is not True or response.get("remote_host")
                or response.get("remote_model") or not isinstance(message, dict)
                or message.get("tool_calls")):
            raise OutputError("invalid_response", diagnostics)
        content = message.get("content")
        diagnostics["content_chars"] = len(content) if isinstance(content, str) else 0
        thinking = message.get("thinking")
        diagnostics["thinking_chars"] = len(thinking) if isinstance(thinking, str) else 0
        if response.get("done_reason") == "length":
            raise OutputError("generation_limit", diagnostics)
        try:
            parsed = json.loads(content)
        except (ValueError, TypeError):
            raise OutputError("invalid_json", diagnostics) from None
        if not isinstance(parsed, dict) or set(parsed) != {"flag"} or not isinstance(parsed["flag"], str):
            raise OutputError("invalid_schema", diagnostics)
        return {"kind": "report", "claims": [{"text": parsed["flag"], "source_ids": ["case"]}],
                "suggestions": [], "_diagnostics": diagnostics}
