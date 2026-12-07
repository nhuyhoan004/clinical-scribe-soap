"""Judge prompt loader.

Mirrors :func:`src.llm.prompts.get_prompt` but keeps evaluation-only prompts out
of the production prompt namespace: nothing here ever runs in the clinical
workflow.
"""

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class JudgePrompt:
    name: str
    version: str
    template: str


def get_judge_prompt(name: str, version: str) -> JudgePrompt:
    path = Path(__file__).with_name(f"{name}_{version}.txt")
    if not path.exists():
        raise FileNotFoundError(f"Judge prompt not found: {name}@{version}")
    return JudgePrompt(name=name, version=version, template=path.read_text(encoding="utf-8"))
