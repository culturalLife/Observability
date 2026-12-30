"""
app/services/autofix/model_routing/router.py
--------------------------------------------
Embedded NeMo Switchyard adapter for two-class defect routing (simple vs complex).

Calls Mistral 5 Nano with low reasoning through the shared Part 2 RateLimiter using the
serverless/sandbox endpoint (MISTRAL_SERVERLESS_API_KEY + VIBE_API_BASE). When a judge fails,
is rate-limited, or gives no usable verdict, the next model in routes.toml
([routes.router.models].judge) is asked. Fails open to "complex" when no judge answers.
"""

from __future__ import annotations

import ast
import asyncio
import json
import logging
import os
import threading
import time
import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional

import httpx
from switchyard.libsy import AlgorithmFactory, LlmResponse, Step
from switchyard.translation import TranslationEngine, WireFormat

from app.integrations.mistral.rate_limiter import get_mistral_limiter
from app.integrations.mistral.utils import parse_llm_json

log = logging.getLogger("mistral_obs.autofix.model_routing")

DEFAULT_ROUTES_PATH = Path(__file__).with_name("routes.toml")
DEFAULT_ROUTE_ID = "switchyard/router"
DEFAULT_JUDGE_REASONING_EFFORT = "low"
DEFAULT_JUDGE_DEADLINE_MS = 60000
MAX_CODE_CHARS = 4000
MAX_TEXT_CHARS = 1200

JudgeCaller = Callable[[Dict[str, Any], "JudgeClientConfig"], Awaitable[Dict[str, Any]]]


@dataclass(frozen=True)
class JudgeClientConfig:
    name: str
    base_url: str
    api_key_env: str
    timeout_ms: int
    reasoning_effort: Optional[str] = DEFAULT_JUDGE_REASONING_EFFORT


@dataclass(frozen=True)
class RoutingConfig:
    routes_path: Path
    raw_toml: str
    route_id: str
    default_class: str
    judge_client: JudgeClientConfig
    target_models: Dict[str, str]
    judge_models: List[str]  # model IDs in the order they are asked
    judge_deadline_ms: int = DEFAULT_JUDGE_DEADLINE_MS


@dataclass(frozen=True)
class DefectClassification:
    """Outcome of classifying one verification run."""

    defect_class: str  # "simple" | "complex"
    reason: str
    used_judge: bool
    used_fallback: bool
    latency_ms: float
    judge_model: Optional[str] = None  # the judge that gave the verdict
    error: Optional[str] = None
    # One entry per judge asked: {"model", "ok", "detail"}; shows why a fallback was needed.
    judge_attempts: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "defect_class": self.defect_class,
            "reason": self.reason,
            "used_judge": self.used_judge,
            "used_fallback": self.used_fallback,
            "latency_ms": round(self.latency_ms, 1),
            "judge_model": self.judge_model,
            "error": self.error,
            "judge_attempts": self.judge_attempts,
        }


def _normalize_openai_base(url: str) -> str:
    clean = (url or "").split("#")[0].strip().rstrip("/")
    if not clean:
        return "https://api.mistral.ai/v1"
    return clean if clean.endswith("/v1") else f"{clean}/v1"


def load_routing_config(
    routes_path: Optional[Path] = None,
    *,
    route_id: str = DEFAULT_ROUTE_ID,
) -> RoutingConfig:
    """Loads routes.toml and resolves runtime endpoint/key defaults from app.core.config."""
    from app.core import config

    path = routes_path or (
        Path(config.AUTOFIX_ROUTING_ROUTES_PATH)
        if config.AUTOFIX_ROUTING_ROUTES_PATH
        else DEFAULT_ROUTES_PATH
    )
    raw_toml = path.read_text(encoding="utf-8")
    data = tomllib.loads(raw_toml)

    route_cfg = next(
        (cfg for cfg in data.get("routes", {}).values() if cfg.get("id") == route_id),
        None,
    )
    if route_cfg is None:
        raise ValueError(f"Route {route_id!r} not found in {path}")

    clients = data.get("llm_clients", {})
    raw_client = clients.get("mistral_judge") or next(iter(clients.values()), None)
    if raw_client is None:
        raise ValueError(f"No [llm_clients.*] entry found in {path}")

    client_name = "mistral_judge" if "mistral_judge" in clients else next(iter(clients))
    # Use the sandbox endpoint configured for Nano/Flash when present; fall back to VIBE_API_BASE / TOML.
    base_url = _normalize_openai_base(
        config.MISTRAL_SANDBOX_BASE_URL or config.VIBE_API_BASE or str(raw_client["base_url"])
    )
    api_key_env = str(raw_client.get("api_key_env") or "MISTRAL_SANDBOX_API_KEY")
    judge_client = JudgeClientConfig(
        name=client_name,
        base_url=base_url,
        api_key_env=api_key_env,
        timeout_ms=int(raw_client.get("timeout_ms", 10000)),
        reasoning_effort=DEFAULT_JUDGE_REASONING_EFFORT,
    )

    handles = AlgorithmFactory.from_toml(raw_toml).build_configured()
    if route_id not in handles:
        raise ValueError(f"Route {route_id!r} was not built by Switchyard from {path}")

    handle = handles[route_id]
    target_models = {k: str(v["id"]) for k, v in handle.target_models().items()}
    judge_models = [
        str(data["targets"][key]["id"])
        for key in (route_cfg.get("models") or {}).get("judge") or ["judge"]
        if key in data.get("targets", {})
    ]
    if not judge_models:
        raise ValueError(f"Route {route_id!r} lists no judge model in {path}")
    default_class = str(route_cfg.get("default_target") or "complex")
    if default_class not in ("simple", "complex"):
        default_class = "complex"

    return RoutingConfig(
        routes_path=path,
        raw_toml=raw_toml,
        route_id=route_id,
        default_class=default_class,
        judge_client=judge_client,
        target_models=target_models,
        judge_models=list(dict.fromkeys(judge_models)),
        judge_deadline_ms=int(route_cfg.get("judge_deadline_ms") or DEFAULT_JUDGE_DEADLINE_MS),
    )


def extract_function_source(source: str, qualname: str, *, limit: int = MAX_CODE_CHARS) -> str:
    """Extracts the target function or method source from Python code via AST."""
    if not source or not qualname:
        return ""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return source[:limit]

    parts = qualname.split(".")
    node: Optional[ast.AST] = tree
    for part in parts:
        body = getattr(node, "body", None)
        if not isinstance(body, list):
            node = None
            break
        node = next(
            (
                item
                for item in body
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                and item.name == part
            ),
            None,
        )
        if node is None:
            break

    if node is None or not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return source[:limit]
    segment = ast.get_source_segment(source, node) or ""
    return segment[:limit]


def build_classification_input(
    *,
    defect_type: str,
    exception_text: str,
    root_cause: str,
    proposed_fix: str,
    function_count: int,
    function_code: str,
) -> str:
    """Formats only the fields permitted for routing classification."""
    payload = {
        "defect_type": (defect_type or "unknown")[:120],
        "exception": (exception_text or "none")[:MAX_TEXT_CHARS],
        "root_cause": (root_cause or "")[:MAX_TEXT_CHARS],
        "proposed_fix": (proposed_fix or "")[:MAX_TEXT_CHARS],
        "function_count": int(function_count),
        "function_code": (function_code or "")[:MAX_CODE_CHARS],
    }
    return json.dumps(payload, indent=2, ensure_ascii=False)


def _resolve_judge_api_key(env_name: str) -> str:
    from app.core import config

    if env_name == "MISTRAL_SANDBOX_API_KEY" and config.MISTRAL_SANDBOX_API_KEY:
        return config.MISTRAL_SANDBOX_API_KEY
    if env_name == "MISTRAL_SERVERLESS_API_KEY" and config.MISTRAL_SERVERLESS_API_KEY:
        return config.MISTRAL_SERVERLESS_API_KEY
    if env_name == "MISTRAL_API_KEY" and config.MISTRAL_API_KEY:
        return config.MISTRAL_API_KEY
    return (os.environ.get(env_name) or "").split("#")[0].strip().strip("'\"")


def _post_judge_chat(body: Dict[str, Any], client: JudgeClientConfig) -> Dict[str, Any]:
    """Sends one OpenAI-chat judge call through Part 2's shared RateLimiter."""
    payload = dict(body)
    # Switchyard encodes OpenAI's max_completion_tokens; Mistral expects max_tokens.
    if "max_completion_tokens" in payload and "max_tokens" not in payload:
        payload["max_tokens"] = payload.pop("max_completion_tokens")
    if client.reasoning_effort and "reasoning_effort" not in payload:
        payload["reasoning_effort"] = client.reasoning_effort

    api_key = _resolve_judge_api_key(client.api_key_env)
    if not api_key:
        raise RuntimeError(f"Environment variable {client.api_key_env!r} is required for the routing judge.")

    url = f"{client.base_url}/chat/completions"
    headers = {"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"}
    timeout_s = max(client.timeout_ms / 1000.0, 0.5)

    def _send() -> httpx.Response:
        with httpx.Client(timeout=timeout_s) as http:
            return http.post(url, json=payload, headers=headers)

    limiter = get_mistral_limiter()
    resp = limiter.run_http_sync(_send, origin="autofix.model_routing.judge")
    # Models differ in the reasoning levels they accept (Medium and Small refuse "low").
    if resp.status_code == 400 and "reasoning_effort" in payload and "reasoning_effort" in resp.text:
        del payload["reasoning_effort"]
        resp = limiter.run_http_sync(_send, origin="autofix.model_routing.judge")
    resp.raise_for_status()
    return dict(resp.json())


async def _default_judge_caller(body: Dict[str, Any], client: JudgeClientConfig) -> Dict[str, Any]:
    return await asyncio.to_thread(_post_judge_chat, body, client)


def _answer_text(content: Any) -> str:
    """The answer in a chat reply. With reasoning on, content is a list of parts; thinking is skipped."""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    return "".join(
        part["text"] for part in content
        if isinstance(part, dict) and part.get("type") == "text" and isinstance(part.get("text"), str)
    )


def _finish_reason(raw_response: Dict[str, Any]) -> Optional[str]:
    choices = raw_response.get("choices")
    return choices[0].get("finish_reason") if isinstance(choices, list) and choices else None


def _parse_verdict(raw_response: Dict[str, Any]) -> tuple[Optional[str], str]:
    choices = raw_response.get("choices")
    if not isinstance(choices, list) or not choices:
        return None, ""
    text = _answer_text((choices[0].get("message") or {}).get("content"))
    try:
        parsed = parse_llm_json(text)
    except json.JSONDecodeError:
        return None, ""
    if not isinstance(parsed, dict):
        return None, ""
    decision = parsed.get("decision")
    target = decision.get("target") if isinstance(decision, dict) else None
    reason = parsed.get("reason") if isinstance(parsed.get("reason"), str) else ""
    return (target if target in ("simple", "complex") else None), reason.strip()


class DefectRouter:
    """Thin in-process Switchyard wrapper that classifies one defect as simple or complex."""

    def __init__(
        self,
        config: Optional[RoutingConfig] = None,
        *,
        judge_caller: Optional[JudgeCaller] = None,
    ) -> None:
        self.config = config or load_routing_config()
        self._handle = AlgorithmFactory.from_toml(self.config.raw_toml).build_configured()[self.config.route_id]
        self._engine = TranslationEngine()
        self._judge_caller: JudgeCaller = judge_caller or _default_judge_caller

    @property
    def target_models(self) -> Dict[str, str]:
        return dict(self.config.target_models)

    async def _ask_judges(
        self,
        body: Dict[str, Any],
        pending: List[str],
        attempts: List[Dict[str, Any]],
        deadline: float,
    ) -> tuple[Dict[str, Any], str, str]:
        """
        Asks the models in `pending` in order until one gives a usable verdict.

        Returns (raw response, class, reason). Each model asked is removed from `pending` and
        recorded in `attempts`. Raises RuntimeError when no model gives a verdict in time.
        """
        while pending:
            remaining_ms = int((deadline - time.perf_counter()) * 1000)
            if remaining_ms <= 0:
                attempts.append({"model": pending[0], "ok": False, "detail": "Not asked: out of time."})
                break
            model = pending.pop(0)
            client = replace(
                self.config.judge_client,
                timeout_ms=min(self.config.judge_client.timeout_ms, remaining_ms),
            )
            try:
                raw = await self._judge_caller({**body, "model": model}, client)
                target, reason = _parse_verdict(raw)
                detail = f"No usable verdict (finish_reason={_finish_reason(raw)})."
            except Exception as exc:  # any failure of one judge means: ask the next one
                raw, target, reason = {}, None, ""
                detail = f"{type(exc).__name__}: {exc}"[:300]
            if target:
                attempts.append({"model": model, "ok": True, "detail": target})
                return raw, target, reason
            attempts.append({"model": model, "ok": False, "detail": detail})
            log.warning("[model_routing] Judge %s gave no verdict: %s", model, detail)
        raise RuntimeError("; ".join(f"{a['model']}: {a['detail']}" for a in attempts) or "no judge left")

    async def classify_async(
        self,
        task_text: str,
        *,
        function_count: int = 1,
    ) -> DefectClassification:
        t0 = time.perf_counter()
        deadline = t0 + self.config.judge_deadline_ms / 1000.0
        pending = list(self.config.judge_models)
        attempts: List[Dict[str, Any]] = []

        if function_count > 1:
            return DefectClassification(
                defect_class="complex",
                reason=f"Fix touches {function_count} functions.",
                used_judge=False,
                used_fallback=False,
                latency_ms=(time.perf_counter() - t0) * 1000.0,
                judge_model=None,
            )

        ir_request = self._engine.decode_request(
            WireFormat.OPENAI_CHAT,
            {"messages": [{"role": "user", "content": task_text}]},
        )["request"]

        parsed_target: Optional[str] = None
        parsed_reason = ""
        error: Optional[str] = None

        try:
            async for step in self._handle.run_stream(ir_request):
                if isinstance(step, Step.CallModel):
                    call = step.call
                    encoded = self._engine.encode_request(WireFormat.OPENAI_CHAT, call.request)
                    body = dict(encoded["body"])

                    async def _respond(body: Dict[str, Any] = body) -> LlmResponse.Agg:
                        nonlocal parsed_target, parsed_reason
                        raw_resp, parsed_target, parsed_reason = await self._ask_judges(
                            body, pending, attempts, deadline,
                        )
                        decoded = self._engine.decode_response(WireFormat.OPENAI_CHAT, raw_resp)
                        return LlmResponse.Agg(decoded["response"])

                    await call.respond(_respond())
        except Exception as exc:
            error = str(exc)
            if parsed_target:
                log.warning("[model_routing] Switchyard failed after the verdict, which is kept: %s", exc)

        if parsed_target is None:
            log.warning("[model_routing] No judge gave a verdict (%s); defaulting to %s", error, self.config.default_class)
            return DefectClassification(
                defect_class=self.config.default_class,
                reason=f"No judge gave a verdict; defaulted to {self.config.default_class}.",
                used_judge=bool(attempts),
                used_fallback=True,
                latency_ms=(time.perf_counter() - t0) * 1000.0,
                error=error,
                judge_attempts=attempts,
            )
        return DefectClassification(
            defect_class=parsed_target,
            reason=parsed_reason or f"Classified as {parsed_target}.",
            used_judge=True,
            used_fallback=False,
            latency_ms=(time.perf_counter() - t0) * 1000.0,
            judge_model=attempts[-1]["model"],
            judge_attempts=attempts,
        )

    def classify(self, task_text: str, *, function_count: int = 1) -> DefectClassification:
        """Synchronous entry point safe to call from worker threads."""
        return asyncio.run(self.classify_async(task_text, function_count=function_count))


_router_lock = threading.Lock()
_default_router: Optional[DefectRouter] = None


def get_default_router() -> DefectRouter:
    global _default_router
    if _default_router is not None:
        return _default_router
    with _router_lock:
        if _default_router is None:
            _default_router = DefectRouter()
        return _default_router


def reset_default_router(router: Optional[DefectRouter] = None) -> None:
    global _default_router
    with _router_lock:
        _default_router = router


def get_routing_targets() -> Dict[str, str]:
    """Returns `{target_key: model_id}` from routes.toml (empty dict on load error)."""
    try:
        return get_default_router().target_models
    except Exception as exc:
        log.warning("[model_routing] Could not load routes.toml: %s", exc)
        return {}


def classify_defect(
    *,
    defect_type: str,
    exception_text: str,
    root_cause: str,
    proposed_fix: str,
    function_count: int,
    function_code: str,
    router: Optional[DefectRouter] = None,
) -> DefectClassification:
    """Classifies a Route B defect as 'simple' or 'complex', failing open to 'complex'."""
    t0 = time.perf_counter()
    if function_count > 1:
        return DefectClassification(
            defect_class="complex",
            reason=f"Fix touches {function_count} functions.",
            used_judge=False,
            used_fallback=False,
            latency_ms=(time.perf_counter() - t0) * 1000.0,
            judge_model=None,
        )
    try:
        active_router = router or get_default_router()
        task_text = build_classification_input(
            defect_type=defect_type,
            exception_text=exception_text,
            root_cause=root_cause,
            proposed_fix=proposed_fix,
            function_count=function_count,
            function_code=function_code,
        )
        return active_router.classify(task_text, function_count=function_count)
    except Exception as exc:
        log.warning("[model_routing] Routing unavailable (%s); defaulting to complex", exc)
        return DefectClassification(
            defect_class="complex",
            reason="Routing unavailable; defaulted to complex.",
            used_judge=False,
            used_fallback=True,
            latency_ms=(time.perf_counter() - t0) * 1000.0,
            error=str(exc),
        )
