from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.types import Command
from pydantic import ValidationError

from src.completeness.models import (
    ActionableReviewDecision,
    ActionableReviewRequest,
    ActionableReviewResponse,
    ClarificationRequest,
    ClarificationResponse,
)
from src.workflow.graph import build_clinical_note_graph
from src.workflow.run_file import get_workflow_timeout_seconds, to_jsonable
from src.workflow.state import initialize_workflow_state, validate_workflow_result

InputFn = Callable[[str], str]
OutputFn = Callable[[str], None]

_HITL_CHECKPOINT_TYPES = (
    ("src.transcript.models", "TranscriptNormalizationResult"),
    ("src.transcript.language", "TranscriptLanguageValidation"),
    ("src.extraction.models", "ClinicalFactsOutput"),
    ("src.extraction.event_models", "ClinicalEventsOutput"),
    ("src.extraction.event_models", "ClinicalEvent"),
    ("src.extraction.event_models", "ClinicalQualifier"),
    ("src.extraction.event_models", "ClinicianReviewAttestation"),
    ("src.extraction.event_models", "NormalizedQualifierValue"),
    ("src.extraction.event_models", "EventEvidence"),
    ("src.extraction.event_models", "EventExtractionIssue"),
    ("src.extraction.event_models", "ReviewCandidate"),
    ("src.extraction.event_models", "UnresolvedClinicalSpan"),
    ("src.extraction.models", "SourceSpan"),
    ("src.completeness.models", "MissingField"),
    ("src.completeness.models", "MissingFieldDiagnostic"),
    ("src.completeness.models", "ActionableReviewItem"),
    ("src.completeness.models", "ActionableReviewDecision"),
    ("src.completeness.models", "StructuredEventReplacement"),
    ("src.completeness.models", "StructuredReviewQualifier"),
    ("src.completeness.models", "ActionableReviewRequest"),
    ("src.completeness.models", "ActionableReviewResponse"),
    ("src.completeness.models", "ActionableReviewHistoryEntry"),
    ("src.completeness.models", "EventCompletenessOutput"),
    ("src.completeness.models", "ClarificationQuestion"),
    ("src.completeness.models", "ClarificationAnswer"),
    ("src.completeness.models", "ClarificationRequest"),
    ("src.completeness.models", "ClarificationResponse"),
    ("src.completeness.models", "ClarificationHistoryEntry"),
    ("src.soap.models", "SOAPOutput"),
    ("src.soap.models", "SOAPSectionItem"),
)


def create_hitl_checkpointer() -> InMemorySaver:
    """Create the trusted in-process serializer used by the no-backend demo."""

    return InMemorySaver(
        serde=JsonPlusSerializer(
            allowed_msgpack_modules=_HITL_CHECKPOINT_TYPES,
        )
    )


def collect_cli_clarification(
    payload: object,
    *,
    input_fn: InputFn = input,
    output_fn: OutputFn = print,
) -> dict[str, Any]:
    """Collect one schema-valid clarification response outside the graph runtime."""

    request = ClarificationRequest.model_validate(payload)
    output_fn(f"\nCần bổ sung thông tin (vòng {request.round}/{request.max_rounds}).")
    answers: list[dict[str, Any]] = []
    for question in request.questions:
        output_fn(f"\n[{question.field}] {question.question}")
        output_fn(f"Nguyên nhân thiếu: {question.missing_reason}")
        for issue in question.related_issues:
            quote = f" — bằng chứng: {issue.raw_quote}" if issue.raw_quote else ""
            output_fn(f"  Cảnh báo {issue.issue_type}: {issue.message}{quote}")

        action = "provide_information"
        if question.allowed_actions != ["provide_information"]:
            output_fn(f"Lựa chọn: {', '.join(question.allowed_actions)}")
            action = input_fn("Chọn thao tác: ").strip()
            while action not in question.allowed_actions:
                output_fn("Thao tác không hợp lệ cho câu hỏi này.")
                action = input_fn("Chọn thao tác: ").strip()

        if question.required_source == "doctor":
            speaker = "doctor"
            output_fn("Nguồn bắt buộc: bác sĩ")
        else:
            raw_speaker = input_fn("Người cung cấp [BN/BS, mặc định BN]: ").strip().casefold()
            speaker = "doctor" if raw_speaker in {"bs", "doctor", "bác sĩ", "bac si"} else "patient"

        if action == "confirm_undetermined":
            answers.append(
                {
                    "field": question.field,
                    "speaker": speaker,
                    "action": action,
                }
            )
            continue

        prompt = "Chẩn đoán: " if action == "provide_diagnosis" else "Nội dung bổ sung: "
        text = input_fn(prompt).strip()
        while not text or "\n" in text or "\r" in text:
            output_fn("Câu trả lời phải là một lượt nói không rỗng.")
            text = input_fn(prompt).strip()
        answers.append(
            {
                "field": question.field,
                "speaker": speaker,
                "action": action,
                "text": text,
            }
        )

    return ClarificationResponse(answers=answers).model_dump(mode="json")


def collect_cli_actionable_review(
    payload: object,
    *,
    input_fn: InputFn = input,
    output_fn: OutputFn = print,
) -> dict[str, Any]:
    """Collect required blocking review decisions outside the graph runtime."""

    request = ActionableReviewRequest.model_validate(payload)
    output_fn(f"\nCần xác minh lâm sàng (vòng {request.round}/{request.max_rounds}).")
    decisions: list[dict[str, Any]] = []
    for item in request.items:
        if item.severity != "blocking":
            continue
        output_fn(f"\n[{item.related_field or item.source_kind}] {item.quote}")
        output_fn(f"Lý do: {item.message}")
        output_fn(f"Thao tác: {', '.join(item.allowed_actions)}")
        action = input_fn("Chọn thao tác: ").strip()
        while action not in item.allowed_actions:
            output_fn("Thao tác không hợp lệ cho review item này.")
            action = input_fn("Chọn thao tác: ").strip()
        decision: dict[str, Any] = {
            "item_id": item.item_id,
            "action": action,
        }
        if action == "edit":
            output_fn(
                "Nhập JSON sự kiện thay thế gồm event_type, text, polarity, "
                "temporal_status, verification_status và qualifiers (có thể rỗng)."
            )
            while True:
                try:
                    decision["replacement"] = json.loads(input_fn("Replacement JSON: ").strip())
                    ActionableReviewDecision.model_validate(decision)
                    break
                except (json.JSONDecodeError, ValidationError) as exc:
                    output_fn(f"Replacement không hợp lệ: {exc}")
        decisions.append(decision)
    return ActionableReviewResponse(decisions=decisions).model_dump(mode="json")


async def run_hitl_file(
    input_path: str | Path,
    output_path: str | Path | None = None,
    *,
    workflow_run_id: str | None = None,
    max_clarification_rounds: int = 2,
    max_actionable_review_rounds: int = 2,
    input_fn: InputFn = input,
    output_fn: OutputFn = print,
) -> dict[str, Any]:
    """Run the workflow and resume actionable-review or missing-field interrupts."""

    input_file = Path(input_path)
    if not input_file.is_file():
        raise FileNotFoundError(f"Không tìm thấy tệp transcript: {input_file}")
    transcript = input_file.read_text(encoding="utf-8")
    if not transcript.strip():
        raise ValueError(f"Tệp transcript rỗng: {input_file}")
    if max_clarification_rounds < 1:
        raise ValueError("max_clarification_rounds phải lớn hơn hoặc bằng 1")
    if max_actionable_review_rounds < 1:
        raise ValueError("max_actionable_review_rounds phải lớn hơn hoặc bằng 1")

    run_id = workflow_run_id or input_file.stem
    checkpointer = create_hitl_checkpointer()
    graph = build_clinical_note_graph(review_mode="interactive", checkpointer=checkpointer)
    config = {"configurable": {"thread_id": run_id}}
    initial_state = initialize_workflow_state(transcript, run_id)
    initial_state["max_clarification_rounds"] = max_clarification_rounds
    initial_state["max_actionable_review_rounds"] = max_actionable_review_rounds
    workflow_timeout = get_workflow_timeout_seconds()
    result = await asyncio.wait_for(
        graph.ainvoke(initial_state, config=config),
        timeout=workflow_timeout,
    )

    while interrupts := result.get("__interrupt__"):
        if len(interrupts) != 1:
            raise RuntimeError("HITL chỉ hỗ trợ một interrupt tuần tự mỗi lần.")
        payload = interrupts[0].value
        if isinstance(payload, dict) and payload.get("type") == "actionable_review_required":
            response = collect_cli_actionable_review(
                payload,
                input_fn=input_fn,
                output_fn=output_fn,
            )
        else:
            response = collect_cli_clarification(
                payload,
                input_fn=input_fn,
                output_fn=output_fn,
            )
        result = await asyncio.wait_for(
            graph.ainvoke(Command(resume=response), config=config),
            timeout=workflow_timeout,
        )

    state = validate_workflow_result(result).model_dump(mode="python")
    destination = Path(output_path) if output_path is not None else Path("outputs") / f"{run_id}_hitl.json"
    destination.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "workflow_run_id": run_id,
        "input_file": str(input_file),
        "state": to_jsonable(state),
    }
    destination.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    output_fn(f"\nworkflow_status: {state['workflow_status']}")
    output_fn(f"output_json: {destination}")
    return state


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Chạy workflow Clinical Scribe SOAP với actionable review và missing-field HITL."
    )
    parser.add_argument("input", type=Path, help="Tệp transcript tiếng Việt UTF-8")
    parser.add_argument("--output", type=Path, help="Đường dẫn JSON đầu ra")
    parser.add_argument("--workflow-run-id", help="Thread/workflow ID ổn định")
    parser.add_argument(
        "--max-clarification-rounds",
        type=int,
        default=2,
        help="Số vòng làm rõ tối đa, mặc định 2",
    )
    parser.add_argument(
        "--max-actionable-review-rounds",
        type=int,
        default=2,
        help="Số vòng xác minh actionable tối đa, mặc định 2",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8")
    args = _build_parser().parse_args(argv)
    try:
        asyncio.run(
            run_hitl_file(
                args.input,
                args.output,
                workflow_run_id=args.workflow_run_id,
                max_clarification_rounds=args.max_clarification_rounds,
                max_actionable_review_rounds=args.max_actionable_review_rounds,
            )
        )
    except (EOFError, KeyboardInterrupt):
        print("Đã hủy phiên HITL.", file=sys.stderr)
        return 130
    except Exception as exc:
        print(f"Chạy workflow HITL thất bại: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
