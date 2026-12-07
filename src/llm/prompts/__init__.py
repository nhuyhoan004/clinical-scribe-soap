from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class PromptTemplate:
    name: str
    version: str
    template: str


def get_prompt(name: str, version: str) -> PromptTemplate:
    path = Path(__file__).with_name(f"{name}_{version}.txt")
    if not path.exists():
        raise FileNotFoundError(f"Prompt not found: {name}@{version}")
    return PromptTemplate(name=name, version=version, template=path.read_text(encoding="utf-8"))
