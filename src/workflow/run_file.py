from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Sequence
from datetime import date, datetime
from enum import Enum
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from src.config import get_settings
from src.llm.config_file import load_llm_config
from src.workflow.graph import build_clinical_note_graph
from src.workflow.state import initialize_workflow_state, validate_workflow_result


def to_jsonable(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return to_jsonable(value.model_dump(mode="python"))
    if isinstance(value, dict):
        return {str(key): to_jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_jsonable(item) for item in value]
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Path):
        return str(value)
    if value is None or isinstance(value, (bool, float, int, str)):
        return value
    raise TypeError(f"Cannot serialize workflow value of type {type(value).__name__}.")


def get_workflow_timeout_seconds() -> float:
    settings = get_settings()
    config = load_llm_config(settings.llm_config_path)
    return float(
        config.get(
            "workflow_timeout_seconds",
            settings.llm_workflow_timeout_seconds,
        )
    )


async def run_file(
    input_path: str | Path,
    output_path: str | Path | None = None,
    *,
    workflow_run_id: str | None = None,
) -> dict[str, Any]:
    """Run the canonical graph with the real configured LLM gateway."""

    input_file = Path(input_path)
    if not input_file.is_file():
        raise FileNotFoundError(f"Không tìm thấy tệp transcript: {input_file}")

    transcript = input_file.read_text(encoding="utf-8")
    if not transcript.strip():
        raise ValueError(f"Tệp transcript rỗng: {input_file}")

    run_id = workflow_run_id or input_file.stem
    graph = build_clinical_note_graph()
    state = await asyncio.wait_for(
        graph.ainvoke(initialize_workflow_state(transcript, run_id)),
        timeout=get_workflow_timeout_seconds(),
    )
    state = validate_workflow_result(state).model_dump(mode="python")

    destination = Path(output_path) if output_path is not None else Path("outputs") / f"{run_id}.json"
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
    return state


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Chạy một tệp transcript qua workflow AI Clinical Scribe SOAP chuẩn.")
    parser.add_argument("input", type=Path, help="Tệp transcript .txt mã hóa UTF-8")
    parser.add_argument(
        "--output",
        type=Path,
        help="Đường dẫn JSON đầu ra; mặc định là outputs/<workflow_run_id>.json",
    )
    parser.add_argument(
        "--workflow-run-id",
        help="Định danh lượt chạy ổn định; mặc định là tên tệp đầu vào",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        state = asyncio.run(
            run_file(
                args.input,
                args.output,
                workflow_run_id=args.workflow_run_id,
            )
        )
    except Exception as error:
        print(f"Chạy workflow AI thất bại: {error}", file=sys.stderr)
        return 1

    print(f"workflow_status: {state.get('workflow_status')}")
    print(f"extraction_status: {state.get('extraction_status')}")
    print(f"icd_retrieval_status: {state.get('icd_retrieval_status')}")
    destination = args.output or Path("outputs") / f"{args.workflow_run_id or args.input.stem}.json"
    print(f"output_json: {destination}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
