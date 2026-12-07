import asyncio
import json

import pytest

from src.extraction.models import ClinicalFactsOutput
from src.workflow.run_file import main, run_file


class FakeGraph:
    def __init__(self):
        self.calls = []

    async def ainvoke(self, state):
        self.calls.append(state)
        return {
            "workflow_status": "pending_review",
            "clinical_facts": ClinicalFactsOutput(facts=[], status="success"),
        }


class SlowGraph:
    async def ainvoke(self, state):
        await asyncio.sleep(1)
        return state


def test_run_file_reads_transcript_invokes_graph_and_writes_json(monkeypatch, tmp_path):
    input_path = tmp_path / "note.txt"
    output_path = tmp_path / "result.json"
    input_path.write_text("BN: ho khan.\n", encoding="utf-8")
    graph = FakeGraph()
    monkeypatch.setattr("src.workflow.run_file.build_clinical_note_graph", lambda: graph)

    result = __import__("asyncio").run(run_file(input_path, output_path, workflow_run_id="test-run"))

    assert len(graph.calls) == 1
    assert graph.calls[0]["workflow_run_id"] == "test-run"
    assert graph.calls[0]["transcript"] == "BN: ho khan.\n"
    assert graph.calls[0]["clarification_questions"] == []
    assert graph.calls[0]["review_package"] is None
    assert result["workflow_status"] == "pending_review"
    payload = json.loads(output_path.read_text(encoding="utf-8"))
    assert payload["workflow_run_id"] == "test-run"
    assert payload["state"]["workflow_status"] == "pending_review"
    assert payload["state"]["clinical_facts"]["status"] == "success"


def test_main_runs_file_command_and_uses_explicit_output_path(monkeypatch, tmp_path, capsys):
    input_path = tmp_path / "note.txt"
    output_path = tmp_path / "nested" / "result.json"
    input_path.write_text("BN: ho.\n", encoding="utf-8")
    graph = FakeGraph()
    monkeypatch.setattr("src.workflow.run_file.build_clinical_note_graph", lambda: graph)

    exit_code = main(
        [
            str(input_path),
            "--output",
            str(output_path),
            "--workflow-run-id",
            "cli-run",
        ]
    )

    assert exit_code == 0
    assert output_path.exists()
    assert "pending_review" in capsys.readouterr().out


@pytest.mark.asyncio
async def test_run_file_enforces_total_workflow_timeout(monkeypatch, tmp_path):
    input_path = tmp_path / "note.txt"
    output_path = tmp_path / "result.json"
    input_path.write_text("BN: ho.\n", encoding="utf-8")
    monkeypatch.setattr(
        "src.workflow.run_file.build_clinical_note_graph",
        lambda: SlowGraph(),
    )
    monkeypatch.setattr(
        "src.workflow.run_file.load_llm_config",
        lambda path: {"workflow_timeout_seconds": 0.01},
    )

    with pytest.raises(TimeoutError):
        await run_file(input_path, output_path)

    assert not output_path.exists()
