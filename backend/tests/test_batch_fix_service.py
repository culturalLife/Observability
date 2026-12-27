"""
Unit tests for batch diagnosis (POST /gitops/batch-propose).
"""

from unittest.mock import MagicMock, patch

from app.schemas.gitops import BatchErrorSpec, BatchProposeFixRequest
from app.services.autofix.batch_fix_service import (
    chunk_file_groups,
    group_errors_by_file,
    propose_fix_batch,
)


def test_batch_schemas_validation():
    errors = [
        BatchErrorSpec(trace_id="tr-1", failing_component="comp_a", anomaly_category="TOOL_CALL_FAILURE"),
        BatchErrorSpec(trace_id="tr-2", failing_component="comp_b", anomaly_category="HANDOFF_STATE_FAILURE"),
    ]
    req = BatchProposeFixRequest(errors=errors, batch_size=2)
    assert len(req.errors) == 2
    assert req.batch_size == 2


def test_group_errors_by_file_and_chunking():
    errors = [
        {"trace_id": "1", "failing_component": "c1", "custom_file_path": "src/file_a.py"},
        {"trace_id": "2", "failing_component": "c2", "custom_file_path": "src/file_a.py"},
        {"trace_id": "3", "failing_component": "c3", "custom_file_path": "src/file_a.py"},
        {"trace_id": "4", "failing_component": "c4", "custom_file_path": "src/file_a.py"},
        {"trace_id": "5", "failing_component": "c5", "custom_file_path": "src/file_b.py"},
    ]

    groups = group_errors_by_file(errors)
    assert len(groups["src/file_a.py"]) == 4
    assert len(groups["src/file_b.py"]) == 1
    # error_index is the request position, whichever file the error landed in
    assert [e["error_index"] for e in groups["src/file_a.py"]] == [1, 2, 3, 4]
    assert groups["src/file_b.py"][0]["error_index"] == 5

    per_file = chunk_file_groups(groups, batch_size=3)
    assert [len(sb) for sb in per_file["src/file_a.py"]] == [3, 1]
    assert [len(sb) for sb in per_file["src/file_b.py"]] == [1]


def test_group_errors_by_file_routes_v2_agent_ids_only():
    v2_id = "123e4567-e89b-12d3-a456-426614174000"
    groups = group_errors_by_file([
        {"trace_id": "1", "failing_component": "CareAgent", "target_agent_id": "ag_123"},
        {"trace_id": "2", "failing_component": "SupportAgent", "target_agent_id": v2_id},
    ])
    # Legacy Agents API ids are no longer cloud agents.
    assert "cloud_agent://ag_123" not in groups
    assert f"cloud_agent://{v2_id}" in groups


@patch("app.services.autofix.batch_fix_service.BatchRemediationAgent")
def test_propose_fix_batch_keeps_request_positions(mock_remed_cls):
    mock_remed = MagicMock()
    mock_remed.diagnose_batch.return_value = {
        "batch_diagnoses": [
            {"error_index": 4, "root_cause": "Fourth: payout adds deductible",
             "recommended_fix": {"summary": "Subtract the deductible"}, "patch_type": "CODE_LOGIC_FIX"},
            {"error_index": 2, "root_cause": "Second: tool schema missing policy_id",
             "recommended_fix": {"summary": "Add policy_id"}, "patch_type": "TOOL_SCHEMA_OR_PARAMETER_FIX"},
        ]
    }
    mock_remed_cls.return_value = mock_remed

    # A sub-batch from a later chunk: its errors already carry their request positions.
    sub_batch = [
        {"trace_id": "tr-2", "failing_component": "lookup_policy", "target_file": "src/a.py", "error_index": 2},
        {"trace_id": "tr-4", "failing_component": "compute_payout", "target_file": "src/a.py", "error_index": 4},
    ]
    proposals = propose_fix_batch(sub_batch)

    assert [p["error_index"] for p in proposals] == [2, 4]
    assert proposals[0]["root_cause"].startswith("Second")
    assert proposals[1]["root_cause"].startswith("Fourth")
    assert proposals[1]["verbal_fix"] == "Subtract the deductible"
    assert "synthetic_test_inputs" not in proposals[0]
    sent = mock_remed.diagnose_batch.call_args.args[0]
    assert [e["error_index"] for e in sent] == [2, 4]


def test_batch_propose_route_returns_input_order():
    from fastapi.testclient import TestClient

    from app.main import app

    def fake_propose(sub_batch, target_repo=None):
        return [{"trace_id": e["trace_id"], "failing_component": e["failing_component"],
                 "error_index": e["error_index"], "target_file": e["target_file"]} for e in sub_batch]

    errors = [
        {"trace_id": "t1", "failing_component": "a", "custom_file_path": "src/one.py"},
        {"trace_id": "t2", "failing_component": "b", "custom_file_path": "src/two.py"},
        {"trace_id": "t3", "failing_component": "c", "custom_file_path": "src/one.py"},
    ]
    with patch("app.services.autofix.batch_fix_service.propose_fix_batch", side_effect=fake_propose), \
         patch("app.services.autofix.fix_history.record_proposal", return_value=None):
        res = TestClient(app).post("/api/gitops/batch-propose", json={"errors": errors, "batch_size": 1})
    assert res.status_code == 200, res.text
    proposals = res.json()["proposals"]
    assert [p["error_index"] for p in proposals] == [1, 2, 3]
    assert [p["trace_id"] for p in proposals] == ["t1", "t2", "t3"]


def test_batch_propose_routes_cloud_agents_to_route_a():
    from fastapi.testclient import TestClient

    from app.main import app

    v2_id = "123e4567-e89b-12d3-a456-426614174000"
    v2_id_2 = "223e4567-e89b-12d3-a456-426614174000"

    def fake_code_propose(sub_batch, target_repo=None):
        return [{
            "trace_id": e["trace_id"], "failing_component": e["failing_component"],
            "error_index": e["error_index"], "target_file": e["target_file"],
        } for e in sub_batch]

    mock_svc = MagicMock()

    def fake_route_a(**kwargs):
        if kwargs["target_agent_id"] == v2_id:
            return {
                "phase": "proposal", "agent_fix_id": "af-1", "target_agent_id": v2_id,
                "failing_component": kwargs["failing_component"], "target_file": f"agent:{v2_id}",
            }
        return {
            "phase": "proposal", "error": "agent unreachable", "target_agent_id": v2_id_2,
            "failing_component": kwargs["failing_component"],
        }

    mock_svc.propose_autofix.side_effect = fake_route_a
    errors = [
        {"trace_id": "t1", "failing_component": "fn_a", "custom_file_path": "src/a.py"},
        {"trace_id": "t2", "failing_component": "AgentOne", "target_agent_id": v2_id},
        {"trace_id": "t3", "failing_component": "AgentTwo", "target_agent_id": v2_id_2},
    ]
    with patch("app.services.autofix.batch_fix_service.propose_fix_batch", side_effect=fake_code_propose), \
         patch("app.api.v1.routes.gitops.get_gitops_service", return_value=mock_svc), \
         patch("app.services.autofix.fix_history.record_proposal", return_value={"id": "h1"}) as mock_rec, \
         patch("app.services.autofix.fix_history.record_error", return_value=None) as mock_err:
        res = TestClient(app).post(
            "/api/gitops/batch-propose",
            json={"errors": errors, "source": "token_efficiency"},
        )

    assert res.status_code == 200, res.text
    proposals = res.json()["proposals"]
    assert [p["error_index"] for p in proposals] == [1, 2, 3]
    assert proposals[1]["agent_fix_id"] == "af-1"
    assert proposals[2]["error"] == "agent unreachable"
    assert mock_svc.propose_autofix.call_count == 2
    assert all(c.kwargs["source"] == "token_efficiency" for c in mock_svc.propose_autofix.call_args_list)
    assert mock_rec.call_count == 1
    assert mock_err.call_count == 1
