"""
Real tool replay (app/services/autofix/tool_replay): finding the code of an agent's tools, running
it in the sandbox, and comparing it with the trace. The tool runner is a real process here.
"""

from __future__ import annotations

import json
import textwrap

import pytest

from app.repositories import agent_fix_repository, tool_list_repository
from app.services.autofix.tool_replay import fidelity, service, session
from app.services.autofix.tool_replay.discovery import ToolSpec, find_tools, target_exists
from app.services.autofix.tool_replay.recorded import RecordedCall, recorded_calls
from app.services.autofix.tool_replay.session import ToolBinding, ToolRunnerError, ToolSandbox

AGENT = "PickupAgent"

SHOP = '''
import datetime as dt
import uuid
from settings import DEPOT   # a bare import of a file in the same folder

TODAY = dt.date.today()
STOCK = {"lamp": 1}


class ServiceError(Exception):
    pass


class Shop:
    def __init__(self):
        self.booked = []

    def call(self, name, arguments):
        handler = getattr(self, f"_tool_{name}", None)
        if handler is None:
            raise ServiceError(f"no operation {name}")
        return handler(**arguments)

    def _tool_schedule_pickup(self, order_id, pickup_date):
        try:
            day = dt.date.fromisoformat(pickup_date)
        except ValueError:
            raise ServiceError(f"422 invalid pickup_date '{pickup_date}'") from None
        if day <= TODAY:
            raise ServiceError("422 the date is in the past")
        self.booked.append(order_id)
        return {"booking_id": uuid.uuid4().hex, "date": day.isoformat(), "count": len(self.booked), "depot": DEPOT}


def take_from_stock(item):
    STOCK[item] -= 1
    return STOCK[item]
'''

GUARDED = '''
import asyncio
import os
import shutil
import socket
import sqlite3
import subprocess
import sys


def connect(host):
    socket.create_connection((host, 80), timeout=2)


def connect_quietly(host):
    try:
        socket.create_connection((host, 80), timeout=2)
    except OSError:
        return {"status": "service down"}


async def connect_async(host):
    await asyncio.open_connection(host, 80)


def start_process():
    subprocess.run([sys.executable, "--version"])


def write_file(path):
    with open(path, "w") as f:
        f.write("changed")
    return "written"


def copy_file(source, path):
    shutil.copy2(source, path)


def delete_file(path):
    os.remove(path)


def open_database(path):
    sqlite3.connect(path).execute("create table if not exists t (a)")


async def wait_a_moment():
    await asyncio.sleep(0)
    return "done"


def environment():
    return dict(os.environ)


def secret():
    return open(".env").read()


def hang():
    import time
    print("this must not disturb the protocol")
    time.sleep(60)


def stop():
    os._exit(3)
'''


def _write(root, files):
    for name, source in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(source), encoding="utf-8")


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    _write(root, {
        "care/shop.py": SHOP,
        "care/settings.py": 'DEPOT = "Leeds"\n',
        "care/workflow.py": f'AGENTS = ["{AGENT}"]\n',
        "guarded.py": GUARDED,
        ".env": "MODE=test\nGROQ_API_KEY=abc123\nDB=postgres://me:pw@host/db\n"
                'SIGNING_KEY="-----BEGIN\nline-of-the-key\n-----END"\nLAST=kept\n',
        "care/.env": "ADMIN_PASSWORD=hunter2\n",
    })
    return root


@pytest.fixture(scope="module")
def box(tmp_path_factory):
    root = tmp_path_factory.mktemp("guarded")
    _write(root, {
        "guarded.py": GUARDED, "care/shop.py": SHOP, "care/settings.py": 'DEPOT = "Leeds"\n',
        ".env": "MODE=test\nGROQ_API_KEY=abc123\n",
    })
    with ToolSandbox(root) as sandbox:
        yield sandbox


def _guarded(*names):
    return [ToolBinding(n, f"guarded:{n}") for n in names]


SHOP_BINDING = ToolBinding("schedule_pickup", "care.shop:Shop.call", "name_and_args")
PICKUP = ToolSpec("schedule_pickup", {"order_id", "pickup_date"})


# ── Tool runner ───────────────────────────────────────────────────────────────

def test_real_tool_answers_the_new_input(box):
    with box.session([SHOP_BINDING], clock="2026-12-30T06:17:06+00:00") as tools:
        wrong = tools.call("schedule_pickup", {"order_id": "A", "pickup_date": "05/01/2027"})
        right = tools.call("schedule_pickup", {"order_id": "A", "pickup_date": "2027-01-05"})
    assert (wrong.ok, wrong.error_type, wrong.error) == (False, "ServiceError", "422 invalid pickup_date '05/01/2027'")
    assert right.ok and right.value["date"] == "2027-01-05" and right.value["depot"] == "Leeds"


def test_tools_share_state_inside_a_run_but_not_between_runs(box):
    stock = ToolBinding("take_from_stock", "care.shop:take_from_stock")
    call = {"order_id": "A", "pickup_date": "2999-01-05"}
    with box.session([SHOP_BINDING, stock]) as tools:
        assert [tools.call("schedule_pickup", call).value["count"] for _ in range(2)] == [1, 2]
        assert tools.call("take_from_stock", {"item": "lamp"}).value == 0
    with box.session([SHOP_BINDING, stock]) as tools:
        assert tools.call("schedule_pickup", call).value["count"] == 1
        assert tools.call("take_from_stock", {"item": "lamp"}).value == 0


def test_the_clock_is_the_clock_of_the_trace(box):
    call = {"order_id": "A", "pickup_date": "2020-06-15"}
    with box.session([SHOP_BINDING], clock="2020-06-01T12:00:00+00:00") as tools:
        assert tools.call("schedule_pickup", call).ok
    with box.session([SHOP_BINDING]) as tools:
        assert tools.call("schedule_pickup", call).error == "422 the date is in the past"


@pytest.mark.parametrize("tool", ["connect", "connect_async"])
@pytest.mark.parametrize("host", ["127.0.0.1", "example.com"])
def test_network_is_blocked_also_to_this_computer(box, tool, host):
    with box.session(_guarded(tool)) as tools:
        result = tools.call(tool, {"host": host})
    assert result.error_type == "ToolBlocked" and "network access" in result.blocked[0]


def test_a_block_is_reported_when_the_tool_hides_it(box):
    with box.session(_guarded("connect_quietly", "wait_a_moment")) as tools:
        hidden = tools.call("connect_quietly", {"host": "example.com"})
        after = tools.call("wait_a_moment", {})
    assert hidden.ok and hidden.blocked
    assert after.value == "done" and after.blocked == []


def test_new_processes_are_blocked(box):
    with box.session(_guarded("start_process")) as tools:
        assert "start a process" in tools.call("start_process", {}).blocked[0]


def test_files_outside_the_copy_cannot_change(box, tmp_path):
    outside = tmp_path / "orders.txt"
    outside.write_text("original", encoding="utf-8")
    with box.session(_guarded("write_file", "copy_file", "delete_file", "open_database")) as tools:
        results = [
            tools.call("write_file", {"path": str(outside)}),
            tools.call("copy_file", {"source": "guarded.py", "path": str(outside)}),
            tools.call("delete_file", {"path": str(outside)}),
            tools.call("open_database", {"path": str(tmp_path / "orders.db")}),
        ]
        inside = tools.call("write_file", {"path": "notes.txt"})
    assert all("outside the repository copy" in r.blocked[0] for r in results)
    assert outside.read_text(encoding="utf-8") == "original" and not (tmp_path / "orders.db").exists()
    assert inside.ok and not inside.blocked


def test_no_secret_reaches_the_tools(repo, monkeypatch):
    monkeypatch.setenv("MISTRAL_SANDBOX_API_KEY", "from-the-backend")
    with ToolSandbox(repo) as sandbox:
        with sandbox.session(_guarded("environment", "secret")) as tools:
            environment = tools.call("environment", {}).value
            env_file = tools.call("secret", {}).value
        nested = (sandbox.root / "care" / ".env").read_text(encoding="utf-8")
        root = sandbox.root
    assert "from-the-backend" not in environment.values()
    assert "MODE=test" in env_file and "LAST=kept" in env_file
    assert not any(s in env_file for s in ("abc123", "me:pw", "line-of-the-key"))
    assert "hunter2" not in nested
    assert not root.exists()
    assert "abc123" in (repo / ".env").read_text(encoding="utf-8")  # the original is not changed


def test_a_slow_tool_and_a_stopped_runner_are_not_tool_errors(box, monkeypatch):
    monkeypatch.setattr(session, "AUTOFIX_TOOL_TIMEOUT_S", 1)
    with box.session(_guarded("hang")) as tools:
        with pytest.raises(ToolRunnerError, match="within 1 s"):
            tools.call("hang", {})
        with pytest.raises(ToolRunnerError):  # a late answer is never used for the next call
            tools.call("hang", {})
    with box.session(_guarded("stop")) as tools:
        with pytest.raises(ToolRunnerError, match="stopped"):
            tools.call("stop", {})


def test_code_that_does_not_load_is_named(box):
    with box.session([ToolBinding("lost", "care.shop:gone"), *_guarded("wait_a_moment")]) as tools:
        assert "gone" in tools.load_errors["lost"]
        with pytest.raises(ToolRunnerError, match="gone"):
            tools.call("lost", {})
        assert tools.call("wait_a_moment", {}).ok


# ── Finding the code ──────────────────────────────────────────────────────────

def test_finds_the_tool_through_the_method_that_picks_it(repo):
    best = find_tools(str(repo), [PICKUP], AGENT)["schedule_pickup"][0]
    assert (best.target, best.style, best.problem) == ("care.shop:Shop.call", "name_and_args", "")


def test_prefers_fitting_inputs_and_code_near_the_agent(repo):
    _write(repo, {
        "aaa.py": "def schedule_pickup(van):\n    return van\n",
        "bbb.py": "def schedule_pickup(order_id, pickup_date):\n    return 1\n",
        "care/near.py": "def schedule_pickup(order_id, pickup_date):\n    return 2\n",
        "care/test_near.py": "def schedule_pickup(order_id, pickup_date):\n    return 3\n",
    })
    found = find_tools(str(repo), [PICKUP], AGENT)["schedule_pickup"]
    assert found[0].target == "care.near:schedule_pickup"
    assert found[-1].target == "aaa:schedule_pickup" and "inputs" in found[-1].problem


@pytest.mark.parametrize("source, target, problem", [
    ('@tool("refund")\ndef pay_back(sku): return 1', "m:pay_back", ""),
    ('def pay_back(sku): return 1\nTOOLS = {"refund": pay_back}', "m:pay_back", ""),
    ("async def refund(sku, dry_run=False): return 1", "m:refund", ""),
    ("import httpx\nclient = httpx.Client()\ndef _send(x): client.post(x)\ndef refund(sku): _send(sku)",
     "m:refund", "outside service"),
    ("class Bank:\n    def __init__(self, url): ...\n    def refund(self, sku): return 1", "m:Bank.refund", "url"),
    ("def refund_policy_text(sku): return 1\n# refund", None, ""),
    # The declaration that the model sees is not the code of the tool
    ('@client_tool\ndef refund(sku):\n    """Refund."""\n    raise NotImplementedError', None, ""),
    ('@client_tool\ndef refund(sku): ...\nclass Bank:\n    def _tool_refund(self, sku): return 1',
     "m:Bank._tool_refund", ""),
])
def test_ways_to_define_a_tool(tmp_path, source, target, problem):
    (tmp_path / "m.py").write_text(source, encoding="utf-8")
    found = find_tools(str(tmp_path), [ToolSpec("refund", {"sku"})])["refund"]
    assert (found[0].target if found else None) == target
    if found:
        assert problem in found[0].problem and bool(problem) == bool(found[0].problem)


def test_finds_the_method_that_picks_tools_by_plain_name(tmp_path):
    (tmp_path / "m.py").write_text(
        "class Desk:\n    def call(self, name, arguments):\n        return getattr(self, name, None)(**arguments)\n"
        "    def refund(self, sku):\n        return 1\n", encoding="utf-8")
    best = find_tools(str(tmp_path), [ToolSpec("refund", {"sku"})])["refund"][0]
    assert (best.target, best.style) == ("m:Desk.call", "name_and_args")


def test_tool_definitions_are_read_from_a_trace(monkeypatch):
    from app.integrations.mistral import agents, observability
    from app.services.autofix.agent_instruction_eval.runner import registered_tool_map

    schema = {"type": "object", "properties": {"sku": {}}}
    definitions = json.dumps([{"type": "function", "name": "refund", "parameters": schema}])
    monkeypatch.setattr(observability, "search_spans_raw",
                        lambda *_a, **_k: [{"span_attributes": {"gen_ai.tool.definitions": definitions}}])
    assert registered_tool_map(agents._extract_v2_span_metadata("id")["tools"]) == {"refund": schema}


def test_draft_without_tool_definitions_says_what_is_missing(client, tools_url):
    client.config["tools"] = []
    reply = client.post(f"{tools_url}/draft")
    assert reply.status_code == 400 and "gen_ai.tool.definitions" in reply.json()["detail"]


def test_target_exists(repo):
    assert target_exists(str(repo), "care.shop:Shop.call") and target_exists(str(repo), "guarded:connect")
    assert not any(target_exists(str(repo), t) for t in ("care.shop:Shop.gone", "care.gone:x", "care.shop", ""))


# ── Trace and comparison ──────────────────────────────────────────────────────

def _span(call_id, date, result, start, error=""):
    span = {
        "tool_name": "schedule_pickup", "tool_call_id": call_id, "start_time": start,
        "tool_call_arguments": json.dumps({"order_id": "A", "pickup_date": date}),
        "span_attributes": {"gen_ai.tool.call.result": json.dumps(result)},
    }
    if error:
        span |= {"status_code": "Error", "status_message": error}
        span["span_attributes"] |= {"exception.type": "ServiceError", "exception.message": error}
    return span


BAD_DATE = "422 invalid pickup_date '05/01/2027'"
SPANS = [  # newest first, as the API returns them
    _span("2", "2027-01-05", {"booking_id": "old", "date": "2027-01-05", "count": 1, "depot": "Leeds"},
          "2026-12-30 06:17:08+00:00"),
    _span("1", "05/01/2027", {"error": BAD_DATE}, "2026-12-30 06:17:06+00:00", BAD_DATE),
    {"tool_name": "schedule_pickup", "tool_call_id": "1", "start_time": "2026-12-30 06:17:05+00:00"},
    {"span_name": "invoke_agent", "start_time": "2026-12-30 06:17:00+00:00"},
]
REAL_PICKUP = {"tool": "schedule_pickup", "kind": "real", "target": "care.shop:Shop.call", "style": "name_and_args"}


def test_recorded_calls_are_in_order_and_not_doubled():
    calls = recorded_calls(SPANS)
    assert [c.arguments["pickup_date"] for c in calls] == ["05/01/2027", "2027-01-05"]
    assert calls[0].error == BAD_DATE and calls[1].error == ""


def test_real_tools_match_the_trace(repo):
    result = fidelity.check_tools(str(repo), [REAL_PICKUP], recorded_calls(SPANS))
    assert result["trusted"] and result["tools"][0] | {"detail": ""} == {
        "tool": "schedule_pickup", "status": "matched", "calls": 2, "matched": 2, "detail": ""}


def test_changed_code_does_not_match_the_trace(repo):
    path = repo / "care" / "settings.py"
    path.write_text('DEPOT = "York"\n', encoding="utf-8")
    result = fidelity.check_tools(str(repo), [REAL_PICKUP], recorded_calls(SPANS))
    assert not result["trusted"]
    assert result["tools"][0]["status"] == "different" and "result.depot" in result["tools"][0]["detail"]


def test_nothing_to_compare_is_not_trusted(repo):
    result = fidelity.check_tools(str(repo), [REAL_PICKUP], [])
    assert not result["trusted"] and result["tools"][0]["status"] == "not_recorded"


@pytest.mark.parametrize("recorded, first, second, expected", [
    ({"a": 1, "id": "x"}, {"a": 1, "id": "y"}, {"a": 1, "id": "z"}, 0),  # id changes on every call
    ({"a": 1, "id": "x"}, {"a": 1, "id": "y"}, {"a": 1, "id": "y"}, 1),
    ({"id": "x"}, {"id": 5}, {"id": 6}, 1),
    ({"a": 1}, {"a": 1.0, "b": 2}, {"a": 1.0, "b": 2}, 1),
    ([1, 2], [1], [1], 1),
    ({"ok": True}, {"ok": 1}, {"ok": 1}, 1),
])
def test_differences(recorded, first, second, expected):
    assert len(fidelity.differences(recorded, first, second)) == expected


def test_an_error_must_be_the_recorded_error():
    call = RecordedCall("t", {}, {"error": "404 no order 'A'"}, error="404 no order 'A'", error_type="ServiceError")
    failed = session.ToolResult(ok=False, error_type="ServiceError", error="404 no order 'A'")
    other = session.ToolResult(ok=False, error_type="KeyError", error="'A1'")
    assert fidelity.compare(call, failed, failed)[0] == "matched"
    assert fidelity.compare(call, other, other)[0] == "different"
    assert fidelity.compare(call, session.ToolResult(ok=True, value={}), failed)[0] == "different"


# ── Tool list and routes ──────────────────────────────────────────────────────

@pytest.fixture
def client(repo, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app.auth.dependencies import authenticate
    from app.auth.sessions import CurrentUser
    from app.main import app

    data = tmp_path / "data"
    monkeypatch.setattr(agent_fix_repository, "_DATA_DIR", data)
    monkeypatch.setattr(agent_fix_repository, "_STORE_FILE", data / "agent_fix_runs.json")
    monkeypatch.setattr(tool_list_repository, "_DATA_DIR", data)
    monkeypatch.setattr(tool_list_repository, "_STORE_FILE", data / "tool_lists.json")
    monkeypatch.setattr(service, "LOCAL_REPO_PATH", str(repo))
    schema = {"type": "object", "properties": {"order_id": {}, "pickup_date": {}}}
    config = {"tools": [{"type": "function", "function": {"name": "schedule_pickup", "parameters": schema}}]}
    monkeypatch.setattr(service, "fetch_agent_config", lambda _id: config)
    monkeypatch.setattr(service, "fetch_spans_raw", lambda _id: SPANS)
    admin = CurrentUser(id="test", email="user 1", name="Test", role="admin", permissions=frozenset())
    monkeypatch.setitem(app.dependency_overrides, authenticate, lambda: admin)
    http = TestClient(app)
    http.config = config
    return http


@pytest.fixture
def tools_url(client):
    fix = agent_fix_repository.create_record({"agent_id": "id", "agent_name": AGENT, "trace_id": "t"})
    return f"/api/agent-fix/{fix['id']}/tools"


def test_code_runs_only_after_a_person_approved_it(client, tools_url):
    assert client.get(tools_url).json()["status"] == "none"
    draft = client.post(f"{tools_url}/draft").json()
    assert draft["status"] == "draft" and draft["tools"][0]["target"] == "care.shop:Shop.call"
    assert client.post(f"{tools_url}/check").status_code == 409

    approved = client.put(tools_url, json={"tools": [{"tool": "schedule_pickup", "kind": "real"}]}).json()
    assert approved["status"] == "approved" and approved["tools"][0]["approved_by"] == "user 1"
    assert client.post(f"{tools_url}/check").json()["trusted"]
    assert client.get(tools_url).json()["check"]["trusted"]


def test_an_approval_stays_until_the_tools_change(client, tools_url, repo):
    client.post(f"{tools_url}/draft")
    client.put(tools_url, json={"tools": [{"tool": "schedule_pickup", "kind": "real"}]})
    assert client.post(f"{tools_url}/draft").json()["status"] == "approved"

    client.config["tools"].append({"type": "function", "function": {"name": "cancel_pickup", "parameters": {}}})
    again = client.post(f"{tools_url}/draft").json()
    assert again["status"] == "draft"
    assert [(t["kind"], bool(t["approved_by"])) for t in again["tools"]] == [("real", True), ("simulated", False)]

    (repo / "care" / "shop.py").unlink()
    assert not any(t["approved_by"] for t in client.post(f"{tools_url}/draft").json()["tools"])


@pytest.mark.parametrize("choices", [
    [],
    [{"tool": "schedule_pickup", "kind": "real"}] * 2,
    [{"tool": "other", "kind": "simulated"}],
    [{"tool": "schedule_pickup", "kind": "real", "target": "os:system"}],
])
def test_wrong_approvals_are_refused(client, tools_url, choices):
    client.post(f"{tools_url}/draft")
    assert client.put(tools_url, json={"tools": choices}).status_code == 400
    assert client.get(tools_url).json()["status"] == "draft"


def test_unknown_fix(client):
    assert client.get("/api/agent-fix/nope/tools").status_code == 404
