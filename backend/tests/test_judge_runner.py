"""
run_judge_on_payload runs a Mistral judge the way the platform runs its scorer: the reply is
constrained to the judge's output spec through client.chat.parse, the scorer's params apply,
and Jinja2 templates with variables are rendered. No network: the client is faked.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from mistralai.client import models
from pydantic import ValidationError

import app.integrations.mistral.judges as judges_int
import app.services.evaluation.judge_service as JS


class _FakeChat:
    """Captures chat.parse kwargs and answers with the given values, validated by the reply model."""

    def __init__(self, answer, analysis="because", parsed_none=False):
        self.answer, self.analysis, self.parsed_none = answer, analysis, parsed_none
        self.calls = []

    def parse(self, response_format, **kwargs):
        self.calls.append({"response_format": response_format, **kwargs})
        parsed = None if self.parsed_none else response_format(analysis=self.analysis, answer=self.answer)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(parsed=parsed))])


@pytest.fixture
def fake_chat(monkeypatch):
    def _install(**kw):
        chat = _FakeChat(**kw)
        monkeypatch.setattr(JS, "get_mistral_client", lambda: SimpleNamespace(chat=chat))
        return chat
    return _install


GOAL_JUDGE = {
    "name": "Goal Check",
    "model_name": "mistral-medium-latest",
    "instructions": "Did the workflow reach its goal?",
    "output": {"type": "CLASSIFICATION", "options": [{"value": "GOAL_ACHIEVED"}, {"value": "GOAL_FAILED"}]},
}


def test_plain_instructions_are_the_system_prompt_and_labels_are_enforced(fake_chat):
    chat = fake_chat(answer="GOAL_FAILED")
    out = JS.run_judge_on_payload(GOAL_JUDGE, "TRACE TEXT")

    assert out == {"verdict": "GOAL_FAILED", "analysis": "because"}
    call = chat.calls[0]
    system, user = call["messages"]
    assert system["role"] == "system" and system["content"].startswith("Did the workflow reach its goal?")
    assert "exactly one of: GOAL_ACHIEVED, GOAL_FAILED" in system["content"]
    assert user == {"role": "user", "content": "TRACE TEXT"}
    assert call["model"] == "mistral-medium-latest"
    assert call["temperature"] == 0.0

    # The strict reply model rejects a label outside the judge's options.
    with pytest.raises(ValidationError):
        call["response_format"](analysis="x", answer="MAYBE")


def test_regression_range_and_scorer_params_come_from_the_judge(fake_chat):
    chat = fake_chat(answer=7.5)
    judge = {
        **GOAL_JUDGE,
        "output": {"type": "REGRESSION", "min": 1.0, "max": 10.0},
        "params": {"temperature": 0.3, "random_seed": 7, "top_p": None, "unknown": 1},
    }
    out = JS.run_judge_on_payload(judge, "TRACE")

    assert out["verdict"] == 7.5
    call = chat.calls[0]
    assert "a number from 1.0 to 10.0" in call["messages"][0]["content"]
    assert call["temperature"] == 0.3 and call["random_seed"] == 7
    assert "top_p" not in call and "unknown" not in call


def test_templated_scorer_is_rendered_into_one_user_message(fake_chat):
    chat = fake_chat(answer="GOAL_ACHIEVED")
    judge = {**GOAL_JUDGE, "instructions": "Judge this conversation:\n{{ transcript }}\n{% if product %}P={{ product }}{% endif %}"}
    JS.run_judge_on_payload(judge, "USER: hi\nASSISTANT: hello")

    messages = chat.calls[0]["messages"]
    assert messages == [{"role": "user", "content": "Judge this conversation:\nUSER: hi\nASSISTANT: hello\n"}]


def test_template_with_one_own_variable_gets_the_payload(fake_chat):
    chat = fake_chat(answer="GOAL_ACHIEVED")
    JS.run_judge_on_payload({**GOAL_JUDGE, "instructions": "Rate: {{ conversation }} {{ attr('user.id') }}"}, "PAYLOAD")
    assert chat.calls[0]["messages"] == [{"role": "user", "content": "Rate: PAYLOAD "}]


def test_no_parsed_answer_returns_none(fake_chat):
    fake_chat(answer="GOAL_ACHIEVED", parsed_none=True)
    assert JS.run_judge_on_payload(GOAL_JUDGE, "TRACE") is None


def test_scorer_to_judge_carries_params_variables_and_version():
    scorer = models.Scorer.model_validate({
        "slug": "helpfulness-1a2b3c4d",
        "name": "Helpfulness",
        "description": None,
        "kind": "llm_judge",
        "created_at": "2026-12-01T00:00:00Z",
        "updated_at": "2026-12-02T00:00:00Z",
        "latest_version": {
            "version": 3,
            "variables": ["conversation"],
            "creator_id": "u1",
            "created_at": "2026-12-02T00:00:00Z",
            "config": {
                "model": "mistral-small-latest",
                "prompt_template": "Rate {{ conversation }}",
                "output_spec": {"type": "numeric", "min": 1, "max": 5},
                "params": {"temperature": 0.2, "random_seed": 11},
            },
        },
    })
    judge = judges_int._scorer_to_judge(scorer)

    assert judge["id"] == "helpfulness-1a2b3c4d"
    assert judge["output"] == {"type": "REGRESSION", "min": 1, "max": 5}
    assert judge["params"]["temperature"] == 0.2 and judge["params"]["random_seed"] == 11
    assert judge["variables"] == ["conversation"] and judge["version"] == 3


def test_scorer_without_params_gets_empty_params():
    scorer = models.Scorer.model_validate({
        "slug": "s-1", "name": "S", "description": None, "kind": "llm_judge",
        "created_at": "2026-12-01T00:00:00Z", "updated_at": "2026-12-01T00:00:00Z",
        "latest_version": {
            "version": 1, "variables": [], "creator_id": "u1", "created_at": "2026-12-01T00:00:00Z",
            "config": {"model": "m", "prompt_template": "p", "output_spec": {"type": "boolean"}},
        },
    })
    judge = judges_int._scorer_to_judge(scorer)
    assert judge["params"] == {}
    assert [o["value"] for o in judge["output"]["options"]] == ["true", "false"]


# ── scorer integration: cache, scoring guide, params, versions ────────────────

class _FakeScorers:
    """In-memory scorers API that counts `get` calls and records create/update configs."""

    def __init__(self, updated_at="2026-12-01T00:00:00Z"):
        self.updated_at = updated_at
        self.gets = 0
        self.created = []
        self.updated = []
        self.config = {"model": "m", "prompt_template": "Judge it.", "params": {"temperature": 0.3},
                       "output_spec": {"type": "categorical", "labels": ["GOOD", "BAD"]}}

    def _scorer(self, version=1):
        return {"slug": "goal-1", "name": "Goal", "description": None, "kind": "llm_judge",
                "created_at": "2026-12-01T00:00:00Z", "updated_at": self.updated_at,
                "latest_version": {"version": version, "variables": [], "config": dict(self.config)}}

    def list(self, **_):
        summary = SimpleNamespace(slug="goal-1", updated_at=self.updated_at)
        return SimpleNamespace(scorers=SimpleNamespace(results=[summary]))

    def get(self, scorer_slug):
        self.gets += 1
        return self._scorer(version=3)

    def get_version(self, scorer_slug, version):
        return {"version": version, "variables": [],
                "config": {**self.config, "prompt_template": f"Version {version} prompt."}}

    def create(self, **kwargs):
        self.created.append(kwargs)
        return self._scorer()

    def update(self, **kwargs):
        self.updated.append(kwargs)
        return self._scorer(version=4)

    def delete(self, scorer_slug):
        return None


@pytest.fixture
def scorers(monkeypatch):
    fake = _FakeScorers()
    client = SimpleNamespace(beta=SimpleNamespace(observability=SimpleNamespace(evaluations=SimpleNamespace(scorers=fake))))
    monkeypatch.setattr(judges_int, "get_mistral_client", lambda: client)
    judges_int._hydrated.clear()
    yield fake
    judges_int._hydrated.clear()


def test_listing_reuses_hydrated_scorers_until_they_change(scorers):
    judges_int.list_judges()
    judges_int.list_judges()
    assert scorers.gets == 1

    scorers.updated_at = "2026-12-05T00:00:00Z"
    listed = judges_int.list_judges()
    assert scorers.gets == 2 and listed["judges"][0]["version"] == 3

    # Callers may change the returned dicts without touching the cache.
    listed["judges"][0]["output"]["options"].clear()
    assert judges_int.list_judges()["judges"][0]["output"]["options"]


def test_create_writes_descriptions_into_the_prompt_and_sends_params(scorers):
    judges_int.create_judge(
        name="Goal", description="d", model_name="m", output_type="CLASSIFICATION",
        instructions="Judge the goal.\n- BAD: The goal was missed.",
        options=[{"value": "GOOD", "description": "The goal was reached."},
                 {"value": "BAD", "description": "The goal was missed."}],
        params={"temperature": 0.1, "random_seed": 7, "bogus": 1, "top_p": None},
    )
    config = scorers.created[0]["config"]
    assert config["prompt_template"] == (
        "Judge the goal.\n- BAD: The goal was missed.\n\nScoring guide:\n- GOOD: The goal was reached."
    )
    assert config["params"] == {"temperature": 0.1, "random_seed": 7}

    judges_int.create_judge(name="Score", description="d", model_name="m", output_type="REGRESSION",
                            instructions="Rate it.", min_val=1, max_val=5, min_desc="Useless", max_desc="Perfect")
    assert scorers.created[1]["config"]["prompt_template"].endswith("Scoring guide:\n- 1.0: Useless\n- 5.0: Perfect")
    assert "params" not in scorers.created[1]["config"]


def test_update_keeps_current_params_and_forgets_the_cached_scorer(scorers):
    judges_int.list_judges()
    judges_int.update_judge("goal-1", instructions="New prompt.")
    assert scorers.updated[0]["config"]["params"] == {"temperature": 0.3}
    assert scorers.updated[0]["config"]["prompt_template"] == "New prompt."
    assert "goal-1" not in judges_int._hydrated

    judges_int.update_judge("goal-1", params={"temperature": 0.0})
    assert scorers.updated[1]["config"]["params"] == {"temperature": 0.0}


def test_fetch_judge_can_pin_a_scorer_version(scorers):
    assert judges_int.fetch_judge("goal-1")["instructions"] == "Judge it."
    pinned = judges_int.fetch_judge("goal-1", version=1)
    assert pinned["instructions"] == "Version 1 prompt." and pinned["version"] == 1