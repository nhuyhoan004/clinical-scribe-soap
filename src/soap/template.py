"""Canonical, file-backed SOAP template registry.

The specialty files under ``templates/soap`` are the single source of truth
for both specialty selection and grounded SOAP rendering. A template can be
passed directly to ``HybridSOAPComposer`` because this model preserves the
renderer contract.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, model_validator

from src.extraction.models import FactCategory

SOAP_SECTION_ORDER = ("subjective", "objective", "assessment", "plan")
SOAP_SECTION_CODES = {
    "subjective": "S",
    "objective": "O",
    "assessment": "A",
    "plan": "P",
}
DEFAULT_TEMPLATE_ID = "general_internal_medicine"
DEFAULT_TEMPLATE_DIRECTORY = Path(__file__).resolve().parents[2] / "templates" / "soap"
DEFAULT_FEW_SHOT_DIRECTORY = DEFAULT_TEMPLATE_DIRECTORY / "fewshots"
DEFAULT_SOAP_RENDER_TEMPLATE_PATH = DEFAULT_TEMPLATE_DIRECTORY / f"{DEFAULT_TEMPLATE_ID}.json"


class SOAPTemplateError(ValueError):
    """Raised when the canonical SOAP template registry is invalid."""


class SOAPFewShotError(ValueError):
    """Raised when the canonical SOAP few-shot catalog is invalid."""


class _TemplateModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class SOAPSectionTemplate(_TemplateModel):
    """Selection, coverage and rendering rules for one SOAP section."""

    title: str = Field(min_length=1)
    category_order: list[FactCategory] = Field(min_length=1)
    required_fields: list[str] = Field(min_length=1)
    instructions: list[str] = Field(min_length=1)
    empty_policy: Literal["omit"] = "omit"

    @model_validator(mode="after")
    def _categories_are_unique(self) -> SOAPSectionTemplate:
        if len(self.category_order) != len(set(self.category_order)):
            raise ValueError("SOAP section category_order must be unique")
        return self

    @property
    def instruction(self) -> str:
        """Backward-compatible singular instruction used by the renderer."""

        return " ".join(self.instructions)

    @property
    def name(self) -> str:
        """Backward-compatible name used by the former service model."""

        return self.title


class FewShotMetadata(_TemplateModel):
    """Auditable provenance for a file-backed reference example."""

    source: Literal["aci_benchmark"]
    source_case_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
    source_split: Literal["train", "valid"]
    source_license: str = Field(min_length=1)
    source_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class FewShotExample(_TemplateModel):
    """A synthetic, source-grounded encounter paired with a SOAP rendering."""

    example_id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    input: str = Field(min_length=1)
    output: dict[str, str]
    metadata: FewShotMetadata | None = None

    @model_validator(mode="after")
    def _validate_complete_note(self) -> FewShotExample:
        if tuple(self.output) != SOAP_SECTION_ORDER:
            raise ValueError(f"few-shot output sections must be ordered as {SOAP_SECTION_ORDER}")
        if any(not content.strip() for content in self.output.values()):
            raise ValueError("few-shot output sections cannot be empty")
        return self

    @property
    def output_by_code(self) -> dict[str, str]:
        """Return a legacy ``S/O/A/P`` view without duplicating stored data."""

        return {SOAP_SECTION_CODES[section]: text for section, text in self.output.items()}


class SOAPTemplate(_TemplateModel):
    """Validated canonical specialty template."""

    schema_version: Literal["2.0"]
    template_id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    display_name: str = Field(min_length=1)
    version: str = Field(pattern=r"^\d+\.\d+\.\d+$")
    language: Literal["vi-VN"]
    use_when: str = Field(min_length=1)
    sections: dict[str, SOAPSectionTemplate]
    missing_data_policy: list[str] = Field(min_length=1)
    few_shot_examples: list[FewShotExample] = Field(default_factory=list)
    source_references: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_sections_and_category_coverage(self) -> SOAPTemplate:
        if tuple(self.sections) != SOAP_SECTION_ORDER:
            raise ValueError(f"SOAP template sections must be ordered as {SOAP_SECTION_ORDER}")

        categories = [category for section in self.sections.values() for category in section.category_order]
        if len(categories) != len(set(categories)):
            raise ValueError("Each fact category must belong to exactly one SOAP section")

        expected = set(get_args(FactCategory))
        actual = set(categories)
        if actual != expected:
            missing = sorted(expected - actual)
            unexpected = sorted(actual - expected)
            raise ValueError(
                f"SOAP template must map every fact category exactly once (missing={missing}, unexpected={unexpected})"
            )

        example_ids = [example.example_id for example in self.few_shot_examples]
        if len(example_ids) != len(set(example_ids)):
            raise ValueError("SOAP template few-shot example ids must be unique")
        return self


# Existing composer imports retain these names. The canonical specialty model
# satisfies the old render-template interface directly.
SOAPRenderSectionTemplate = SOAPSectionTemplate
SOAPRenderTemplate = SOAPTemplate


class SOAPTemplateRegistry:
    """Discover and validate specialty templates without hard-coded ids."""

    def __init__(self, directory: str | Path | None = None) -> None:
        self.directory = Path(directory) if directory is not None else DEFAULT_TEMPLATE_DIRECTORY

    def load_all(self) -> dict[str, SOAPTemplate]:
        if not self.directory.is_dir():
            raise SOAPTemplateError(f"SOAP template directory does not exist: {self.directory}")

        paths = sorted(self.directory.glob("*.json"))
        if not paths:
            raise SOAPTemplateError(f"No SOAP template files found in: {self.directory}")

        templates: dict[str, SOAPTemplate] = {}
        for path in paths:
            template = _load_template_file(path)
            if not template.few_shot_examples:
                raise SOAPTemplateError(
                    f"Invalid SOAP template {path.name}: at least one synthetic example is required"
                )
            if template.template_id in templates:
                raise SOAPTemplateError(f"Duplicate SOAP template id: {template.template_id}")
            templates[template.template_id] = template
        return templates

    def get(self, template_id: str | None = None) -> SOAPTemplate:
        """Return one template; no id selects the safe general fallback."""

        selected_id = template_id or DEFAULT_TEMPLATE_ID
        templates = self.load_all()
        try:
            return templates[selected_id]
        except KeyError as exc:
            available = ", ".join(sorted(templates))
            raise SOAPTemplateError(f"Unknown SOAP template '{selected_id}'. Available: {available}") from exc

    def get_default(self) -> SOAPTemplate:
        """Return ``general_internal_medicine``, the canonical fallback."""

        return self.get(DEFAULT_TEMPLATE_ID)

    def build_prompt(self, template_id: str, transcript: str) -> str:
        """Build the legacy text prompt from canonical structured data."""

        if not transcript.strip():
            raise SOAPTemplateError("Transcript cannot be empty")

        template = self.get(template_id)
        section_blocks: list[str] = []
        for section_name, section in template.sections.items():
            code = SOAP_SECTION_CODES[section_name]
            required = "; ".join(section.required_fields)
            instructions = " ".join(section.instructions)
            categories = ", ".join(section.category_order)
            section_blocks.append(
                f"{code} — {section.title}\n"
                f"Nhóm fact theo thứ tự: {categories}\n"
                f"Trường cần trình bày khi có fact nguồn: {required}\n"
                f"Hướng dẫn: {instructions}"
            )

        examples: list[str] = []
        for example in template.few_shot_examples:
            note = "\n".join(
                f"{SOAP_SECTION_CODES[section]} — {content}" for section, content in example.output.items()
            )
            examples.append(f"INPUT\n{example.input}\nOUTPUT\n{note}")

        missing_policy = "\n".join(f"- {rule}" for rule in template.missing_data_policy)
        rendered_sections = "\n\n".join(section_blocks)
        rendered_examples = "\n\n".join(examples)
        return (
            "Bạn là trợ lý soạn bản nháp SOAP bằng tiếng Việt. "
            "Chỉ diễn đạt fact có nguồn; không tự thêm chẩn đoán, thuốc, lời khuyên, số đo "
            "hoặc nhãn dữ liệu thiếu. Bỏ qua trường không có fact nguồn.\n\n"
            f"Template: {template.display_name} ({template.template_id}, v{template.version})\n"
            f"Phạm vi: {template.use_when}\n\n"
            f"CHÍNH SÁCH GROUNDING\n{missing_policy}\n\n"
            f"CẤU TRÚC\n{rendered_sections}\n\n"
            f"FEW-SHOT THAM KHẢO (DỮ LIỆU HƯ CẤU)\n{rendered_examples}\n\n"
            f"TRANSCRIPT CẦN SOẠN\n{transcript.strip()}\n\n"
            "Chỉ trả về bốn khối S, O, A, P; bỏ qua mọi trường không có trong nguồn."
        )


class SOAPFewShotRegistry:
    """Discover prompt examples from the non-recursive canonical catalog."""

    def __init__(self, directory: str | Path | None = None) -> None:
        self.directory = Path(directory) if directory is not None else DEFAULT_FEW_SHOT_DIRECTORY
        self._cache: dict[str, FewShotExample] | None = None

    def load_all(self) -> dict[str, FewShotExample]:
        if self._cache is not None:
            return dict(self._cache)
        if not self.directory.is_dir():
            raise SOAPFewShotError(f"SOAP few-shot directory does not exist: {self.directory}")

        root = self.directory.resolve()
        paths = sorted(
            (path for path in self.directory.iterdir() if path.is_file() and path.suffix.lower() == ".json"),
            key=lambda path: path.name,
        )
        if not paths:
            raise SOAPFewShotError(f"No SOAP few-shot files found in: {self.directory}")

        examples: dict[str, FewShotExample] = {}
        source_case_ids: set[str] = set()
        for path in paths:
            if path.is_symlink() or path.resolve().parent != root:
                raise SOAPFewShotError(f"SOAP few-shot entries must be direct regular files: {path.name}")
            example = _load_few_shot_file(path)
            if example.metadata is None:
                raise SOAPFewShotError(f"Invalid SOAP few-shot {path.name}: metadata is required")
            if example.example_id in examples:
                raise SOAPFewShotError(f"Duplicate SOAP few-shot example id: {example.example_id}")
            if example.metadata.source_case_id in source_case_ids:
                raise SOAPFewShotError(f"Duplicate SOAP few-shot source case id: {example.metadata.source_case_id}")
            examples[example.example_id] = example
            source_case_ids.add(example.metadata.source_case_id)
        self._cache = examples
        return dict(examples)


def _load_template_file(path: Path) -> SOAPTemplate:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        return SOAPTemplate.model_validate(payload)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        raise SOAPTemplateError(f"Invalid SOAP template {path.name}: {exc}") from exc


def _load_few_shot_file(path: Path) -> FewShotExample:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        return FewShotExample.model_validate(payload)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        raise SOAPFewShotError(f"Invalid SOAP few-shot {path.name}: {exc}") from exc


def load_soap_render_template(
    path: str | Path | None = None,
) -> SOAPRenderTemplate:
    """Load a composer-compatible template; default to general medicine."""

    if path is None:
        return SOAPTemplateRegistry().get_default()
    return _load_template_file(Path(path))


# Compatibility aliases for the former service-level registry naming.
SoapSection = SOAPSectionTemplate
SoapTemplate = SOAPTemplate
SoapTemplateError = SOAPTemplateError
SoapTemplateRegistry = SOAPTemplateRegistry


__all__ = [
    "DEFAULT_FEW_SHOT_DIRECTORY",
    "DEFAULT_SOAP_RENDER_TEMPLATE_PATH",
    "DEFAULT_TEMPLATE_DIRECTORY",
    "DEFAULT_TEMPLATE_ID",
    "FewShotExample",
    "FewShotMetadata",
    "SOAPFewShotError",
    "SOAPFewShotRegistry",
    "SOAPRenderSectionTemplate",
    "SOAPRenderTemplate",
    "SOAPSectionTemplate",
    "SOAPTemplate",
    "SOAPTemplateError",
    "SOAPTemplateRegistry",
    "SOAP_SECTION_CODES",
    "SOAP_SECTION_ORDER",
    "SoapSection",
    "SoapTemplate",
    "SoapTemplateError",
    "SoapTemplateRegistry",
    "load_soap_render_template",
]
