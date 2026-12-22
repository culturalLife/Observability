"""
Shared fixtures for Auto-Fix regression tests (tests/autofix/).

Managed by Mistral Observability Auto-Fix — autofix-conftest-version: 2
Each test in this folder was written to reproduce one production failure and guards its
fix from then on. Fixtures here only use the standard library and pytest (scripted_agent_model
imports mistralai only when a test uses it).

Fixtures
--------
load_replay(name)        the recorded trace data for a test (tests/autofix/fixtures/<name>.json):
                         failing span inputs, LLM calls (messages in/out), tool calls, exception.
recorded_llm(outputs)    fake Mistral / OpenAI client that answers with recorded outputs in order
                         and records every call (.calls) for assertions on model, max_tokens, prompt.
                         Covers chat.complete / parse / stream (and their _async forms),
                         chat.completions.create, agents.complete and beta.conversations.start / append.
scripted_agent_model(outputs)
                         for code built on `from mistralai import agents`: a ScriptedModel replying with
                         the recorded outputs; run `agent.override(model=model).run(...)`, then
                         `model.assert_consumed()`. Skips the test when mistralai-agents is not installed.
fake_tracer              OpenTelemetry-like tracer whose spans accept any call.
concurrency_probe        ConcurrencyProbe: fake async/sync I/O with a delay that records how many
                         calls overlapped (max_in_flight) — for latency defects.
Outbound network access is blocked in every test (loopback allowed).
"""

from __future__ import annotations

import asyncio
import json
import socket
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Dict, Iterable, List, Optional, Union
from unittest.mock import MagicMock

import pytest

FIXTURES_DIR = Path(__file__).parent / "fixtures"
_LOOPBACK = {"127.0.0.1", "localhost", "::1"}


def pytest_configure(config):
    config.addinivalue_line("markers", "autofix_repro: reproduces a production failure; fails before the fix")
    config.addinivalue_line("markers", "autofix_context: guards existing behaviour; passes before and after")


class AutofixNetworkBlocked(RuntimeError):
    """Its own type, so a blocked call can never pass for a production RuntimeError."""


@pytest.fixture(autouse=True)
def _autofix_block_network(monkeypatch):
    real_connect = socket.socket.connect

    def guarded(self, address):
        host = str(address[0] if isinstance(address, tuple) and address else address).lower()
        if host not in _LOOPBACK and not host.startswith("127."):
            raise AutofixNetworkBlocked(f"Network access is blocked in Auto-Fix tests ({address!r}); use recorded_llm or a fake.")
        return real_connect(self, address)

    monkeypatch.setattr(socket.socket, "connect", guarded)


# ── Replay data ───────────────────────────────────────────────────────────────

@pytest.fixture
def load_replay() -> Callable[[str], Dict[str, Any]]:
    def _load(name: str) -> Dict[str, Any]:
        path = FIXTURES_DIR / (name if name.endswith(".json") else f"{name}.json")
        return json.loads(path.read_text(encoding="utf-8"))
    return _load


def _output_texts(source: Union[Dict[str, Any], Iterable[Any]]) -> List[str]:
    """Recorded LLM answers from a replay bundle or a plain list of strings/dicts."""
    if isinstance(source, dict):
        return [str(c.get("output_text") or "") for c in source.get("llm_calls") or []]
    texts = []
    for item in source:
        if isinstance(item, dict):
            texts.append(json.dumps(item))
        else:
            texts.append(str(item))
    return texts


class RecordedLLM:
    """
    Fake LLM client. Supports the common call shapes:
      Mistral:  client.chat.complete(...), await client.chat.complete_async(...)
                client.chat.parse(response_format=Model, ...)  -> choices[0].message.parsed
                for event in client.chat.stream(...)           -> event.data.choices[0].delta.content
                client.beta.conversations.start(...) / append(...) -> .outputs[0].content
      OpenAI:   client.chat.completions.create(...), client.completions.create(...)
    Answers come from `outputs` in order; after the last one the last answer repeats
    (set strict=True to fail instead). Every call's kwargs are kept in `.calls`.
    """

    def __init__(self, outputs: List[str], strict: bool = False, model: str = "recorded"):
        self.outputs = list(outputs) or [""]
        self.strict = strict
        self.model = model
        self.calls: List[Dict[str, Any]] = []
        self.chat = SimpleNamespace(
            complete=self._complete,
            complete_async=self._complete_async,
            parse=self._parse,
            parse_async=self._parse_async,
            stream=self._stream,
            stream_async=self._stream_async,
            completions=SimpleNamespace(create=self._complete),
        )
        self.completions = SimpleNamespace(create=self._complete)
        self.agents = SimpleNamespace(complete=self._complete, complete_async=self._complete_async)
        conversations = SimpleNamespace(
            start=self._conversation, append=self._conversation,
            start_async=self._conversation_async, append_async=self._conversation_async,
        )
        self.beta = SimpleNamespace(conversations=conversations)

    def _next(self) -> str:
        index = len(self.calls) - 1
        if index >= len(self.outputs):
            if self.strict:
                raise AssertionError(f"LLM called {index + 1} times; only {len(self.outputs)} answers were recorded.")
            index = len(self.outputs) - 1
        return self.outputs[index]

    def _response(self, text: str, kwargs: Dict[str, Any]) -> Any:
        message = SimpleNamespace(content=text, role="assistant", tool_calls=None)
        prompt_chars = sum(len(str(m.get("content", ""))) for m in kwargs.get("messages") or [] if isinstance(m, dict))
        return SimpleNamespace(
            id="recorded",
            model=kwargs.get("model", self.model),
            choices=[SimpleNamespace(index=0, message=message, finish_reason="stop")],
            usage=SimpleNamespace(prompt_tokens=prompt_chars // 4, completion_tokens=len(text) // 4,
                                  total_tokens=(prompt_chars + len(text)) // 4),
        )

    def _complete(self, *args: Any, **kwargs: Any) -> Any:
        self.calls.append(dict(kwargs))
        return self._response(self._next(), kwargs)

    async def _complete_async(self, *args: Any, **kwargs: Any) -> Any:
        return self._complete(*args, **kwargs)

    def _parse(self, response_format: Any = None, *args: Any, **kwargs: Any) -> Any:
        """chat.parse: the recorded text, validated into `response_format` as `.message.parsed`."""
        response = self._complete(*args, response_format=response_format, **kwargs)
        message = response.choices[0].message
        try:
            message.parsed = response_format.model_validate_json(message.content)
        except Exception:
            message.parsed = None
        return response

    async def _parse_async(self, response_format: Any = None, *args: Any, **kwargs: Any) -> Any:
        return self._parse(response_format, *args, **kwargs)

    def _chunk(self, text: str, finish_reason: Optional[str]) -> Any:
        delta = SimpleNamespace(content=text, role="assistant", tool_calls=None)
        choice = SimpleNamespace(index=0, delta=delta, finish_reason=finish_reason)
        return SimpleNamespace(data=SimpleNamespace(id="recorded", model=self.model, choices=[choice], usage=None))

    def _stream(self, *args: Any, **kwargs: Any) -> Any:
        """chat.stream: iterates events whose data.choices[0].delta.content is the recorded text."""
        text = self._complete(*args, **kwargs).choices[0].message.content
        return iter([self._chunk(text, None), self._chunk("", "stop")])

    async def _stream_async(self, *args: Any, **kwargs: Any) -> Any:
        events = list(self._stream(*args, **kwargs))

        async def gen():
            for event in events:
                yield event
        return gen()

    def _conversation(self, *args: Any, **kwargs: Any) -> Any:
        """beta.conversations.start / append (Agents API): the recorded text as one message output."""
        text = self._complete(*args, **kwargs).choices[0].message.content
        entry = SimpleNamespace(type="message.output", role="assistant", content=text)
        return SimpleNamespace(conversation_id="recorded", outputs=[entry], usage=None)

    async def _conversation_async(self, *args: Any, **kwargs: Any) -> Any:
        return self._conversation(*args, **kwargs)

    @property
    def call_count(self) -> int:
        return len(self.calls)

    def prompt_chars(self, call_index: int = -1) -> int:
        """Characters of message content sent in one call (token-bloat assertions)."""
        msgs = self.calls[call_index].get("messages") or []
        return sum(len(str(m.get("content", ""))) for m in msgs if isinstance(m, dict))


@pytest.fixture
def recorded_llm() -> Callable[..., RecordedLLM]:
    def _make(outputs: Union[Dict[str, Any], Iterable[Any]], strict: bool = False) -> RecordedLLM:
        return RecordedLLM(_output_texts(outputs), strict=strict)
    return _make


@pytest.fixture
def scripted_agent_model() -> Callable[..., Any]:
    """
    For agents built with `from mistralai import agents`: a ScriptedModel that replies with the
    recorded outputs in order. Use `agent.override(model=model).run(...)`; tool calls can be
    scripted with `agents.testing.call(name, **arguments)` items in `outputs`.
    """
    agents = pytest.importorskip("mistralai.agents")

    def _make(outputs: Union[Dict[str, Any], Iterable[Any]]) -> Any:
        steps = []
        items = outputs if not isinstance(outputs, dict) else _output_texts(outputs)
        for item in items:
            steps.append(item if not isinstance(item, (str, dict)) else agents.testing.reply(
                item if isinstance(item, str) else json.dumps(item)))
        return agents.testing.ScriptedModel(steps)
    return _make


# ── Tracing ───────────────────────────────────────────────────────────────────

class _FakeTracer:
    def __init__(self):
        self.spans: List[str] = []

    @contextmanager
    def start_as_current_span(self, name: str, *args: Any, **kwargs: Any):
        self.spans.append(name)
        yield MagicMock(name=f"span:{name}")

    def start_span(self, name: str, *args: Any, **kwargs: Any):
        self.spans.append(name)
        return MagicMock(name=f"span:{name}")


@pytest.fixture
def fake_tracer() -> _FakeTracer:
    return _FakeTracer()


# ── Latency helpers ───────────────────────────────────────────────────────────

class ConcurrencyProbe:
    """
    Fake I/O that takes `delay` seconds and records overlap.

        probe = concurrency_probe(delay=0.05)
        fetch = probe.async_fn(result=lambda doc_id: {"id": doc_id})
        await target(ids, fetch=fetch)
        assert probe.max_in_flight > 1      # calls ran concurrently
        assert probe.call_count == len(ids)

    Keep delays small (0.02–0.1s): the assertion is on overlap, not on wall time.
    """

    def __init__(self, delay: float = 0.05):
        self.delay = delay
        self.in_flight = 0
        self.max_in_flight = 0
        self.calls: List[Any] = []
        self.timeline: List[tuple] = []
        self._lock = threading.Lock()

    def _enter(self, args: Any) -> None:
        with self._lock:
            self.calls.append(args)
            self.in_flight += 1
            self.max_in_flight = max(self.max_in_flight, self.in_flight)
            self.timeline.append(("start", time.perf_counter(), args))

    def _exit(self, args: Any) -> None:
        with self._lock:
            self.in_flight -= 1
            self.timeline.append(("end", time.perf_counter(), args))

    @property
    def call_count(self) -> int:
        return len(self.calls)

    def async_fn(self, result: Optional[Callable[..., Any]] = None, delay: Optional[float] = None):
        async def fake(*args: Any, **kwargs: Any) -> Any:
            self._enter(args or tuple(kwargs.values()))
            try:
                await asyncio.sleep(self.delay if delay is None else delay)
                return result(*args, **kwargs) if callable(result) else result
            finally:
                self._exit(args)
        return fake

    def sync_fn(self, result: Optional[Callable[..., Any]] = None, delay: Optional[float] = None):
        def fake(*args: Any, **kwargs: Any) -> Any:
            self._enter(args or tuple(kwargs.values()))
            try:
                time.sleep(self.delay if delay is None else delay)
                return result(*args, **kwargs) if callable(result) else result
            finally:
                self._exit(args)
        return fake


@pytest.fixture
def concurrency_probe() -> Callable[..., ConcurrencyProbe]:
    def _make(delay: float = 0.05) -> ConcurrencyProbe:
        return ConcurrencyProbe(delay)
    return _make
