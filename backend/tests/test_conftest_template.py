"""
The Auto-Fix conftest template (copied into client repos as tests/autofix/conftest.py): its fake
LLM covers chat.parse, chat.stream and beta.conversations, and scripted_agent_model drives code
built on `from mistralai import agents`. Runs the template in a throwaway pytest project.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

from app.services.autofix.verification import engine

CLIENT_TEST = '''
import asyncio
import json

from pydantic import BaseModel


class Decision(BaseModel):
    decision: str


def test_parse_stream_and_conversations(recorded_llm):
    client = recorded_llm(['{"decision": "allow"}', "streamed text", "conversation reply"])

    res = client.chat.parse(response_format=Decision, model="m", messages=[{"role": "user", "content": "hi"}])
    assert res.choices[0].message.parsed == Decision(decision="allow")

    events = list(client.chat.stream(model="m", messages=[]))
    assert "".join(e.data.choices[0].delta.content for e in events) == "streamed text"
    assert events[-1].data.choices[0].finish_reason == "stop"

    convo = client.beta.conversations.start(agent_id="a", inputs="hi")
    assert convo.outputs[0].content == "conversation reply"
    assert client.call_count == 3 and client.calls[0]["model"] == "m"


def test_parse_of_text_that_does_not_fit_gives_no_parsed(recorded_llm):
    client = recorded_llm(["not json"])
    assert client.chat.parse(response_format=Decision, messages=[]).choices[0].message.parsed is None


def test_async_forms(recorded_llm):
    client = recorded_llm(['{"decision": "deny"}', "a"])

    async def go():
        parsed = (await client.chat.parse_async(response_format=Decision, messages=[])).choices[0].message.parsed
        chunks = [e async for e in await client.chat.stream_async(messages=[])]
        return parsed, chunks

    parsed, chunks = asyncio.run(go())
    assert parsed.decision == "deny" and chunks[0].data.choices[0].delta.content == "a"


def test_scripted_agent_model_drives_an_agents_sdk_agent(scripted_agent_model):
    from mistralai import agents

    model = scripted_agent_model(["The order shipped."])
    agent = agents.Agent(model="mistral-small-latest", instructions="Answer order questions.")
    state = asyncio.run(agent.override(model=model).run("Where is order 7?"))
    assert isinstance(state, agents.Completed) and state.text == "The order shipped."
    model.assert_consumed()
'''


def test_template_fakes_cover_the_newer_mistral_call_shapes(tmp_path: Path):
    autofix = tmp_path / "tests" / "autofix"
    autofix.mkdir(parents=True)
    shutil.copy(engine._CONFTEST_TEMPLATE, autofix / "conftest.py")
    (autofix / "test_template_features.py").write_text(CLIENT_TEST, encoding="utf-8")

    proc = subprocess.run(
        [sys.executable, "-m", "pytest", str(autofix), "-q", "-p", "no:cacheprovider", "-o", "addopts="],
        cwd=tmp_path, capture_output=True, text=True, timeout=300,
    )
    assert proc.returncode == 0, proc.stdout[-3000:] + proc.stderr[-2000:]
    assert "4 passed" in proc.stdout


def test_template_version_is_bumped_so_managed_conftests_update():
    text = engine._CONFTEST_TEMPLATE.read_text(encoding="utf-8")
    assert "autofix-conftest-version: 2" in text
