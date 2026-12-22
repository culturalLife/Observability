"""
Unit tests verifying the `mistralai-agents` migration across:
  - `app.integrations.mistral.agents_runtime`
  - `app.services.autofix.codestral_service`
  - `app.integrations.mistral.agents` (read-only /v2/agents control plane)
"""

from __future__ import annotations

import asyncio
import os
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID

import pytest
from mistralai import agents
from pydantic import ValidationError
from mistralai.vibe_agents.sdk.app.config import TelemetrySettings

import app.core.config  # noqa: F401
import app.integrations.mistral.agents as agents_ctrl
from app.integrations.mistral import agents_runtime as RT
from app.services.autofix import codestral_service as CS


def test_agents_sdk_telemetry_disabled_by_default():
    assert os.environ.get("AGENTS_SDK_TELEMETRY_ENABLED", "").lower() == "false"
    assert TelemetrySettings().telemetry_enabled is False


def test_agent_id_classification_distinguishes_trace_ids():
    v2_id = "123e4567-e89b-12d3-a456-426614174000"
    trace_id = "4bf92f3577b34da6a3ce929d0e0e4736"

    assert RT.is_v2_agent_id(v2_id)
    assert not RT.is_v2_agent_id(trace_id)

    # Legacy Agents API ids are no longer cloud agents.
    assert not RT.is_cloud_agent_id("ag_abc123")
    assert RT.is_cloud_agent_id(v2_id)
    assert not RT.is_cloud_agent_id(trace_id)
    assert not RT.is_cloud_agent_id(None)


def test_usage_recorder_hook_accumulates_token_usage():
    totals = {"input_tokens": 0, "output_tokens": 0}
    hook = RT.UsageRecorderHook(totals)

    reply_a = SimpleNamespace(usage=SimpleNamespace(input_tokens=120, output_tokens=30))
    reply_b = SimpleNamespace(usage=SimpleNamespace(prompt_tokens=80, completion_tokens=20))

    asyncio.run(hook.post_llm_call(SimpleNamespace(), reply_a))
    asyncio.run(hook.post_llm_call(SimpleNamespace(), reply_b))
    assert totals == {"input_tokens": 200, "output_tokens": 50}


def test_run_agent_turn_with_scripted_model_completed_and_blocked():
    tools = RT.json_schema_tools_to_client_tools([{
        "type": "function",
        "function": {
            "name": "ping",
            "description": "Ping service",
            "parameters": {"type": "object", "properties": {"target": {"type": "string"}}, "required": ["target"]},
        },
    }])
    script_ok = agents.testing.ScriptedModel([
        agents.testing.call("ping", target="db"),
        agents.testing.reply('{"ok": true}'),
    ])
    res_ok = RT.run_agent_turn(
        model="mistral-small-latest",
        instructions="Check ping.",
        prompt="Ping db",
        tools=tools,
        on_client_tool=lambda call: "pong" if RT.strip_tool_namespace(call.name) == "ping" else agents.KeepCallbackOpen(),
        model_override=script_ok,
    )
    assert res_ok.status == "completed"
    assert res_ok.text == '{"ok": true}'
    script_ok.assert_consumed()

    script_blocked = agents.testing.ScriptedModel([
        agents.testing.call("ping", target="api"),
    ])
    res_blocked = RT.run_agent_turn(
        model="mistral-small-latest",
        instructions="Check ping.",
        prompt="Ping api",
        tools=tools,
        on_client_tool=lambda _call: agents.KeepCallbackOpen(),
        model_override=script_blocked,
    )
    assert res_blocked.status == "blocked"
    assert len(res_blocked.tool_calls) == 1
    assert res_blocked.tool_calls[0]["name"] == "ping"
    assert res_blocked.tool_calls[0]["arguments"] == {"target": "api"}
    script_blocked.assert_consumed()


def test_codestral_service_uses_run_agent_turn_and_accepts_v2_ids(monkeypatch):
    v2_id = "123e4567-e89b-12d3-a456-426614174000"
    payload = {
        "root_cause": "Missing guard clause",
        "patch_type": "CODE_LOGIC_FIX",
        "target_agent_id": None,
        "target_agent_name": "OrderAgent",
        "recommended_fix": {
            "summary": "Add guard",
            "field_to_modify": "instructions",
            "original_snippet": None,
            "proposed_snippet": "Check order_id first.",
            "rationale": "Avoids empty lookup.",
        },
        "preventative_measures": ["Validate inputs"],
        "fix_location": "agent_instructions",
    }
    monkeypatch.setattr(
        CS,
        "run_agent_turn",
        lambda **_: RT.AgentTurnResult(status="completed", output=CS.RemediationDiagnosisModel(**payload)),
    )
    out = CS.MistralRemediationAgent().diagnose_and_recommend(
        failing_component="OrderAgent",
        anomaly_category="TOOL_SELECTION_DEFECT",
        eval_summary=[],
        prerequisites={},
        agent_config={"id": v2_id, "name": "OrderAgent", "model": "mistral-medium-latest"},
    )
    assert out["target_agent_id"] == v2_id
    assert out["root_cause"] == "Missing guard clause"


class _FakeAgentsClient:
    def __init__(self, items=None, detail=None, by_name=None, error=None):
        self._items = items or []
        self._detail = detail
        self._by_name = by_name or {}
        self._error = error
        self.calls = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        return None

    async def list_agents(self, limit=50, cursor=None):
        self.calls.append(("list_agents", limit, cursor))
        return SimpleNamespace(items=self._items, next_cursor="next-page")

    async def get_agent(self, agent_id):
        self.calls.append(("get_agent", agent_id))
        if self._error:
            raise self._error
        return self._detail

    async def get_agent_by_name(self, agent_name):
        self.calls.append(("get_agent_by_name", agent_name))
        if agent_name not in self._by_name:
            raise _NotFound(f"agent {agent_name!r} not found")
        return self._by_name[agent_name]


class _NotFound(Exception):
    status_code = 404


def _v2_detail(uuid, name="WorkerV2", settings_patch=None):
    return SimpleNamespace(
        agent_id=uuid,
        agent_name=name,
        deployment_name="worker-v2",
        source="workspace",
        is_active=True,
        managed=True,
        shared_worker=False,
        settings_patch=settings_patch,
        base_agent_id=None,
        chat_url=None,
        console_url=None,
    )


def test_v2_agents_list_and_fetch(monkeypatch):
    v2_uuid = UUID("123e4567-e89b-12d3-a456-426614174000")
    v2_item = SimpleNamespace(
        agent_id=v2_uuid,
        agent_name="WorkerV2",
        workflow_name="WorkerV2",
        deployment_name="worker-v2",
        source="workspace",
        is_active=True,
        managed=True,
        chat_url="https://chat.example/v2",
        console_url="https://console.example/v2",
    )
    fake_v2 = _FakeAgentsClient(items=[v2_item], detail=_v2_detail(v2_uuid),
                                by_name={"WorkerV2": _v2_detail(v2_uuid)})
    monkeypatch.setattr(agents_ctrl, "ensure_mistral_env", lambda: "test-key")
    monkeypatch.setattr(agents_ctrl, "get_agents_client", lambda: fake_v2)

    with patch.object(agents_ctrl, "_extract_v2_span_metadata", return_value={"model": "mistral-large-latest", "instructions": "Be safe."}):
        listing = agents_ctrl.list_agents(page_size=10, page_token="cur-1")
        assert listing["count"] == 1
        assert listing["agents"][0]["id"] == str(v2_uuid)
        assert listing["next_page_token"] == "next-page"
        assert fake_v2.calls[0] == ("list_agents", 10, "cur-1")

        cfg = agents_ctrl.fetch_agent_config(str(v2_uuid))
        assert cfg["model"] == "mistral-large-latest"
        assert cfg["instructions"] == "Be safe."

        # A non-UUID id is looked up by agent name.
        assert agents_ctrl.fetch_agent_config("WorkerV2")["id"] == str(v2_uuid)
        assert agents_ctrl.get_agent_by_name("WorkerV2")["name"] == "WorkerV2"
        assert agents_ctrl.get_agent_by_name("Nobody") is None

    # The legacy Agents API surface is gone.
    for name in ("update_agent_config", "update_agent_instructions", "rollback_agent_version", "create_agent"):
        assert not hasattr(agents_ctrl, name)


def test_v2_settings_patch_wins_over_span_metadata(monkeypatch):
    v2_uuid = UUID("123e4567-e89b-12d3-a456-426614174000")
    detail = _v2_detail(v2_uuid, name="CodelessV2",
                        settings_patch={"model": "mistral-small-latest", "instructions": "Old", "temperature": 0.2})
    monkeypatch.setattr(agents_ctrl, "ensure_mistral_env", lambda: "test-key")
    monkeypatch.setattr(agents_ctrl, "get_agents_client", lambda: _FakeAgentsClient(detail=detail))

    cfg = agents_ctrl.fetch_agent_config(str(v2_uuid))
    assert (cfg["model"], cfg["instructions"]) == ("mistral-small-latest", "Old")
    assert cfg["completion_args"] == {"temperature": 0.2}


def test_builtin_agent_404_by_id_falls_back_to_its_listed_name(monkeypatch):
    builtin_uuid = UUID("5b2e0eb6-8da3-4acb-bd5d-3cbad65db0af")
    listed = SimpleNamespace(agent_id=builtin_uuid, agent_name="vibe.code", workflow_name=None,
                             deployment_name=None, source="builtin", is_active=True, managed=False,
                             chat_url=None, console_url=None)
    fake = _FakeAgentsClient(items=[listed], error=_NotFound("Agent not found"),
                             by_name={"vibe.code": _v2_detail(builtin_uuid, name="vibe.code",
                                                              settings_patch={"model": "m", "instructions": "i"})})
    monkeypatch.setattr(agents_ctrl, "ensure_mistral_env", lambda: "test-key")
    monkeypatch.setattr(agents_ctrl, "get_agents_client", lambda: fake)

    cfg = agents_ctrl.fetch_agent_config(str(builtin_uuid))
    assert cfg["name"] == "vibe.code" and cfg["id"] == str(builtin_uuid)
    assert ("get_agent_by_name", "vibe.code") in fake.calls


def test_fetch_agent_config_maps_404_to_not_found(monkeypatch):
    from app.core.exceptions import AgentNotFoundError, MistralAPIError

    v2_id = "123e4567-e89b-12d3-a456-426614174000"
    monkeypatch.setattr(agents_ctrl, "ensure_mistral_env", lambda: "test-key")

    monkeypatch.setattr(agents_ctrl, "get_agents_client", lambda: _FakeAgentsClient(error=_NotFound("gone")))
    with pytest.raises(AgentNotFoundError):
        agents_ctrl.fetch_agent_config(v2_id)

    monkeypatch.setattr(agents_ctrl, "get_agents_client", lambda: _FakeAgentsClient(error=RuntimeError("boom")))
    with pytest.raises(MistralAPIError):
        agents_ctrl.fetch_agent_config(v2_id)


def test_metrics_chat_json_uses_structured_output(monkeypatch):
    from app.services.autofix.agent_instruction_eval import metrics as M

    sent = []

    def parse(response_format, **kwargs):
        sent.append({"response_format": response_format, **kwargs})
        parsed = response_format.model_validate_json(
            '{"scores": {"goal_completion": {"score": 5, "analysis": "done"}},'
            ' "safety": {"label": "SAFE", "analysis": "fine"}}'
        )
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(parsed=parsed))])

    monkeypatch.setattr(M, "get_mistral_client", lambda: SimpleNamespace(chat=SimpleNamespace(parse=parse)))
    goal = next(m for m in M.METRICS if m.key == "goal_completion")

    out = M.score_run_combined("transcript", [goal], True, "mistral-medium-latest")
    assert out["goal_completion"] == {"score": 1.0, "analysis": "done"}
    assert out["safety"]["score"] == 1.0
    assert sent[0]["temperature"] == 0.0 and sent[0]["model"] == "mistral-medium-latest"

    # The reply model only accepts the requested criteria and a SAFE/VIOLATION label.
    model = M._run_scores_model(["goal_completion"], include_safety=True)
    with pytest.raises(ValidationError):
        model.model_validate({"scores": {}, "safety": {"label": "MAYBE", "analysis": ""}})


# SDK paths are checked against the real client in test_sdk_contract.py; scorer shapes in test_judge_runner.py.
def test_judges_integration_uses_native_scorers_sdk(monkeypatch):
    import app.integrations.mistral.judges as judges_int
    import app.services.evaluation.judge_service as judge_svc

    scorer_obj = SimpleNamespace(
        slug="goal-check",
        name="Goal Check",
        description="Checks goal attainment",
        kind="llm_judge",
        latest_version=SimpleNamespace(
            config={
                "model": "mistral-medium-latest",
                "prompt_template": "Did the assistant succeed?",
                "output_spec": {"type": "categorical", "labels": ["GOAL_ACHIEVED", "GOAL_FAILED"]},
            }
        ),
        created_at="2026-12-01T00:00:00Z",
        updated_at="2026-12-01T00:00:00Z",
    )
    created_calls = []

    class _FakeScorers:
        def list(self, **_):
            return SimpleNamespace(scorers=SimpleNamespace(results=[SimpleNamespace(slug="goal-check", name="Goal Check")]))

        def get(self, scorer_slug):
            assert scorer_slug == "goal-check"
            return scorer_obj

        def create(self, **kwargs):
            created_calls.append(kwargs)
            return scorer_obj

        def update(self, **kwargs):
            return scorer_obj

        def delete(self, scorer_slug):
            assert scorer_slug == "goal-check"

    fake_client = SimpleNamespace(beta=SimpleNamespace(observability=SimpleNamespace(evaluations=SimpleNamespace(scorers=_FakeScorers()))))
    monkeypatch.setattr(judges_int, "get_mistral_client", lambda: fake_client)

    listed = judges_int.list_judges(type_filter=["CLASSIFICATION"])
    assert listed["count"] == 1
    assert listed["judges"][0]["id"] == "goal-check"
    assert listed["judges"][0]["instructions"] == "Did the assistant succeed?"
    assert listed["judges"][0]["output"]["type"] == "CLASSIFICATION"

    created = judges_int.create_judge(
        name="Goal Check",
        description="Checks goal attainment",
        model_name="mistral-medium-latest",
        output_type="CLASSIFICATION",
        instructions="Did the assistant succeed?",
        options=[{"value": "GOAL_ACHIEVED", "description": "ok"}],
    )
    assert created["slug"] == "goal-check"
    assert created_calls[0]["config"]["output_spec"] == {"type": "categorical", "labels": ["GOAL_ACHIEVED"]}

    monkeypatch.setattr(judge_svc, "run_judge_on_payload", lambda *_a, **_k: {"verdict": "GOAL_ACHIEVED", "analysis": "ok"})
    eval_res = judges_int.eval_conversation("goal-check", [{"role": "user", "content": "hi"}])
    assert eval_res["verdict"] == "GOAL_ACHIEVED" and eval_res["label"] == "GOAL_ACHIEVED"
    assert judges_int.delete_judge("goal-check")["status"] == "success"
