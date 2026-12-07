from __future__ import annotations

import asyncio
import json
import re
import unicodedata
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol, TypeVar

from pydantic import BaseModel

from src.extraction.downstream_projection import FACT_CATEGORY_TO_SOAP_SECTION
from src.extraction.models import ClinicalFact, ClinicalFactsOutput
from src.llm.prompts import get_prompt
from src.llm.request import LLMRequest
from src.soap.models import (
    SOAPOutput,
    SOAPRenderContext,
    SOAPRenderOutput,
    SOAPSectionItem,
    SOAPSubsectionName,
)
from src.soap.organizer import organize_soap_facts, subsection_rank
from src.soap.retrieval import DynamicSOAPRetriever, RetrievedSOAPExample, SOAPRetrievalResult
from src.soap.template import SOAPRenderTemplate

T = TypeVar("T", bound=BaseModel)

SECTION_CATEGORIES: dict[str, frozenset[str]] = {
    section: frozenset(
        category for category, mapped_section in FACT_CATEGORY_TO_SOAP_SECTION.items() if mapped_section == section
    )
    for section in ("subjective", "objective", "assessment", "plan")
}

_SECTION_BY_CATEGORY = FACT_CATEGORY_TO_SOAP_SECTION
_RENDER_SECTIONS = ("subjective", "objective", "assessment", "plan")

_DISCLAIMER = (
    "Bản nháp SOAP được sắp xếp trực tiếp từ các sự kiện đã kiểm chứng; "
    "bác sĩ phải kiểm tra và xác nhận trước khi sử dụng."
)


class SOAPComposerError(RuntimeError):
    """Controlled failure for invalid fact input."""


class SOAPRenderValidationError(SOAPComposerError):
    """The LLM render violated the grounded skeleton contract."""


@dataclass(frozen=True)
class _FactGroup:
    section: str
    subsection: SOAPSubsectionName
    facts: tuple[ClinicalFact, ...]

    @property
    def fact_ids(self) -> list[str]:
        return [fact.fact_id for fact in self.facts]

    @property
    def surface_text(self) -> str:
        texts = []
        for fact in self.facts:
            source = fact.text
            if self.section == "assessment":
                has_source_modifier = (
                    fact.assertion == "negated"
                    and _NEGATION_RE.search(fact.text)
                    or fact.assertion == "uncertain"
                    and _UNCERTAINTY_RE.search(fact.text)
                    or fact.temporality == "past"
                    and _PAST_RE.search(fact.text)
                    or fact.temporality == "resolved"
                    and _RESOLVED_RE.search(fact.text)
                )
                source = fact.text if has_source_modifier else fact.concept
            texts.append(_canonical_section_text(source, self.section))
        return texts[0] if len(set(texts)) == 1 else "; ".join(texts)


class StructuredSOAPLLM(Protocol):
    async def structured(self, prompt: str | LLMRequest, output_schema: type[T]) -> T:
        """Return a Pydantic-validated structured response."""


class SOAPRetriever(Protocol):
    def retrieve(
        self,
        facts: Sequence[ClinicalFact],
        context: SOAPRenderContext | None = None,
        *,
        exclude_case_id: str | None = None,
    ) -> SOAPRetrievalResult:
        """Select a render template and bounded, train-only examples."""


def _canonical_sections(facts: Sequence[ClinicalFact]) -> dict[str, list[SOAPSectionItem]]:
    """Build the public four-section draft without allowing code to infer clinical content."""

    sections: dict[str, list[SOAPSectionItem]] = {section: [] for section in SECTION_CATEGORIES}
    for fact in facts:
        section = _SECTION_BY_CATEGORY[fact.category]
        if section == "plan" and fact.temporality != "planned":
            raise SOAPComposerError(f"Plan fact must have temporality='planned': {fact.fact_id}")

    for group in _group_facts(facts):
        section = group.section
        sections[section].append(
            SOAPSectionItem(
                text=group.surface_text,
                fact_ids=group.fact_ids,
                subsection=group.subsection,
            )
        )

    # Keep list presentation out of the persisted SOAP content. The frontend
    # renders every item with one consistent bullet; embedding markers here
    # produced numbered Assessment items and doubled Plan bullets.
    return sections


_LATERALITY_RE = re.compile(r"\b(?:trái|phải|hai bên|song phương|left|right|bilateral)\b", re.IGNORECASE)
_GROUP_TOKEN_STOP = {
    "bac",
    "benh",
    "biet",
    "cho",
    "co",
    "cua",
    "da",
    "danh",
    "duoc",
    "gia",
    "ghi",
    "hien",
    "khong",
    "kham",
    "la",
    "mot",
    "nhan",
    "si",
    "tai",
    "thay",
    "toi",
    "va",
}
_PLAN_FAMILY_PATTERNS = {
    "medication": re.compile(r"\b(?:thuoc|ke|dung|uong|tiem|boi|xit|nho|truyen|mg|ml|mcg|lieu)\b", re.I),
    "investigation": re.compile(r"\b(?:xet nghiem|chup|x quang|sieu am|ct|mri|noi soi|do)\b", re.I),
    "followup": re.compile(r"\b(?:tai kham|hen|theo doi|follow up)\b", re.I),
}


def _group_facts(facts: Sequence[ClinicalFact]) -> list[_FactGroup]:
    """Create stable, source-ordered groups without crossing semantic safety boundaries."""

    subsection_by_fact_id = organize_soap_facts(facts)
    source_rank = {fact.fact_id: index for index, fact in enumerate(facts)}
    groups: list[_FactGroup] = []
    for fact in facts:
        section = _SECTION_BY_CATEGORY[fact.category]
        subsection = subsection_by_fact_id[fact.fact_id]
        if groups and _facts_can_group(groups[-1], fact, subsection=subsection):
            previous = groups[-1]
            groups[-1] = _FactGroup(
                section=section,
                subsection=subsection,
                facts=(*previous.facts, fact),
            )
        else:
            groups.append(_FactGroup(section=section, subsection=subsection, facts=(fact,)))
    return sorted(
        groups,
        key=lambda group: (
            _RENDER_SECTIONS.index(group.section),
            subsection_rank(group.section, group.subsection),
            min(source_rank[fact.fact_id] for fact in group.facts),
        ),
    )


def _facts_can_group(
    group: _FactGroup,
    candidate: ClinicalFact,
    *,
    subsection: SOAPSubsectionName,
) -> bool:
    previous = group.facts[-1]
    section = _SECTION_BY_CATEGORY[candidate.category]
    if group.section != section or group.subsection != subsection or section == "assessment":
        return False
    if _requires_locked_render(previous) != _requires_locked_render(candidate):
        return False
    if (previous.assertion, previous.temporality, previous.assessment_type) != (
        candidate.assertion,
        candidate.temporality,
        candidate.assessment_type,
    ):
        return False
    if _has_group_conflict(group.facts, candidate):
        return False
    # Keep distinct extracted claims atomic in the public SOAP representation.
    # Besides making provenance review unambiguous, this prevents one sentence
    # from citing several independently accepted facts. Exact duplicate
    # surfaces are still coalesced so repeated extraction/recovery records do
    # not create duplicate clinical prose.
    if previous.text == candidate.text:
        return True
    return False


def _has_group_conflict(existing: Sequence[ClinicalFact], candidate: ClinicalFact) -> bool:
    candidate_numbers = _numeric_atoms(candidate.text)
    candidate_laterality = {value.casefold() for value in _LATERALITY_RE.findall(candidate.text)}
    for fact in existing:
        numbers = _numeric_atoms(fact.text)
        if numbers and candidate_numbers and numbers != candidate_numbers:
            return True
        laterality = {value.casefold() for value in _LATERALITY_RE.findall(fact.text)}
        if laterality and candidate_laterality and laterality != candidate_laterality:
            return True
    return False


def _semantic_group_tokens(fact: ClinicalFact) -> set[str]:
    return {
        token
        for token in _fold_tokens(f"{fact.concept} {fact.text}")
        if (len(token) > 2 or token in {"ho", "te"}) and token not in _GROUP_TOKEN_STOP and not token.isdigit()
    }


def _evidence_turns(fact: ClinicalFact) -> set[int]:
    return {evidence.turn_index for evidence in fact.evidence}


def _turn_distance(left: ClinicalFact, right: ClinicalFact) -> int:
    return min(abs(a - b) for a in _evidence_turns(left) for b in _evidence_turns(right))


def _plan_family(fact: ClinicalFact) -> str:
    folded = " ".join(_fold_tokens(f"{fact.concept} {fact.text}"))
    for family, pattern in _PLAN_FAMILY_PATTERNS.items():
        if pattern.search(folded):
            return family
    return "care_action"


def _canonical_section_text(text: str, section: str) -> str:
    """Remove only code-owned provenance wrappers from the SOAP surface."""

    text = text.strip()
    if section == "subjective":
        # The section heading already makes the patient provenance explicit.
        # Avoid repeating it at the start of every Subjective bullet.
        stripped = re.sub(
            r"^(?:(?:Bệnh nhân|Người bệnh)(?:\s+(?:cho biết|nghĩ mình))?\s*[:,-]?\s*)+",
            "",
            text,
            count=1,
            flags=re.IGNORECASE,
        ).strip()
        return stripped or text
    if section == "objective":
        return re.sub(r"^Khám ghi nhận\s+", "", text, count=1, flags=re.IGNORECASE).strip()
    if section == "assessment":
        return re.sub(r"^Bác sĩ đánh giá\s+", "", text, count=1, flags=re.IGNORECASE).strip()
    if section == "plan":
        return re.sub(r"^Bác sĩ dự kiến\s+", "", text, count=1, flags=re.IGNORECASE).strip()
    return text


class SOAPComposer:
    """Deterministic extractive composer retained as the safe fallback."""

    async def compose(
        self,
        facts_output: ClinicalFactsOutput | Sequence[ClinicalFact],
        *,
        context: SOAPRenderContext | None = None,
        safety_identifier: str | None = None,
    ) -> SOAPOutput:
        facts = _resolved_facts(facts_output)
        sections = _canonical_sections(facts)

        return SOAPOutput(
            disclaimer=_DISCLAIMER,
            generation_mode="deterministic",
            **sections,
        )


class HybridSOAPComposer:
    """Render a code-owned four-section SOAP skeleton, then validate or fall back safely."""

    def __init__(
        self,
        *,
        gateway: StructuredSOAPLLM,
        template: SOAPRenderTemplate | None = None,
        retriever: SOAPRetriever | None = None,
        fallback: SOAPComposer | None = None,
        retrieval_timeout_seconds: float = 30.0,
        render_timeout_seconds: float = 30.0,
    ) -> None:
        if retrieval_timeout_seconds <= 0 or render_timeout_seconds <= 0:
            raise ValueError("SOAP retrieval and render timeouts must be positive")
        self.gateway = gateway
        self.template = template
        self.retriever = retriever or DynamicSOAPRetriever()
        self.fallback = fallback or SOAPComposer()
        self.retrieval_timeout_seconds = retrieval_timeout_seconds
        self.render_timeout_seconds = render_timeout_seconds

    async def compose(
        self,
        facts_output: ClinicalFactsOutput | Sequence[ClinicalFact],
        *,
        context: SOAPRenderContext | None = None,
        safety_identifier: str | None = None,
    ) -> SOAPOutput:
        facts = _resolved_facts(facts_output)
        if context is not None and not isinstance(context, SOAPRenderContext):
            context = SOAPRenderContext.model_validate(context)
        template = self.template
        examples: tuple[RetrievedSOAPExample, ...] = ()
        few_shot_example_ids: list[str] = []
        retrieval_mode = "not_run"
        render_warnings: list[str] = []

        try:
            if template is None:
                retrieval = await asyncio.wait_for(
                    asyncio.to_thread(
                        self.retriever.retrieve,
                        facts,
                        context,
                        exclude_case_id=context.exclude_case_id if context else None,
                    ),
                    timeout=self.retrieval_timeout_seconds,
                )
                template = retrieval.template
                examples = retrieval.examples
                few_shot_example_ids = list(retrieval.metadata.selected_example_ids)
                retrieval_mode = retrieval.metadata.retrieval_mode
                render_warnings.extend(retrieval.metadata.warnings)

            locked_facts = [fact for fact in facts if _requires_locked_render(fact)]
            renderable_facts = [fact for fact in facts if not _requires_locked_render(fact)]
            renderable_groups = [
                group for group in _group_facts(facts) if group.facts and not _requires_locked_render(group.facts[0])
            ]
            # Modifier-sensitive facts stay code-owned. The provider receives the remaining
            # facts in all four SOAP sections and must preserve the deterministic grouping.
            skeleton = _build_skeleton(renderable_facts, template, groups=renderable_groups)
            request = _build_render_request(
                template,
                skeleton,
                few_shot_text="\n\n".join(_render_example(example) for example in examples),
                safety_identifier=safety_identifier,
            )
            rendered = await asyncio.wait_for(
                self.gateway.structured(request, SOAPRenderOutput),
                timeout=self.render_timeout_seconds,
            )
            rendered = _hydrate_render_subsections(rendered, renderable_groups)
            rendered, restored_fact_ids = _restore_omitted_facts(
                rendered,
                renderable_facts,
                template,
                groups=renderable_groups,
            )
            if restored_fact_ids:
                render_warnings.append(
                    "SOAP renderer bỏ sót fact; hệ thống đã chèn lại nguyên văn các fact_id: "
                    + ", ".join(restored_fact_ids)
                )
            _validate_render(
                rendered,
                renderable_facts,
                template,
                examples=examples,
                groups=renderable_groups,
            )
            _validate_render_safety(rendered, renderable_facts)

            rendered = _merge_locked_facts(rendered, locked_facts, facts)
            rendered = _strip_section_wrappers(rendered)
            if locked_facts:
                render_warnings.append(
                    "SOAP modifier-sensitive facts được code khóa nguyên nghĩa: "
                    + ", ".join(fact.fact_id for fact in locked_facts)
                )
            final_sections = {section: getattr(rendered, section) for section in _RENDER_SECTIONS}
        except Exception as exc:
            fallback = await self.fallback.compose(
                facts,
                context=context,
                safety_identifier=safety_identifier,
            )
            fallback_template_id = template.template_id if template is not None else "general_internal_medicine"
            fallback_template_version = template.version if template is not None else "2.0.0"
            validation_detail = f": {exc}" if isinstance(exc, SOAPRenderValidationError) else ""
            render_warnings.append(
                "SOAP LLM/template/retrieval không hợp lệ; đã dùng deterministic fallback "
                f"({type(exc).__name__}{validation_detail})."
            )
            return fallback.model_copy(
                update={
                    "template_id": fallback_template_id,
                    "template_version": fallback_template_version,
                    "generation_mode": "deterministic_fallback",
                    "few_shot_example_ids": few_shot_example_ids,
                    "retrieval_mode": retrieval_mode,
                    "render_warnings": list(dict.fromkeys(render_warnings)),
                }
            )

        return SOAPOutput(
            **final_sections,
            disclaimer=_DISCLAIMER,
            template_id=template.template_id,
            template_version=template.version,
            generation_mode="llm_rendered",
            few_shot_example_ids=few_shot_example_ids,
            retrieval_mode=retrieval_mode,
            render_warnings=list(dict.fromkeys(render_warnings)),
        )


def _requires_locked_render(fact: ClinicalFact) -> bool:
    return (
        fact.review_status == "warning_review"
        or fact.assertion in {"negated", "uncertain"}
        or fact.temporality in {"past", "resolved"}
        or fact.surface_locked
    )


def _locked_render_text(fact: ClinicalFact) -> str:
    text = fact.text.strip()
    prefixes: list[str] = []
    if fact.temporality == "past" and not _PAST_RE.search(text):
        prefixes.append("Trước đây")
    elif fact.temporality == "resolved" and not _RESOLVED_RE.search(text):
        prefixes.append("Đã hết")
    if fact.assertion == "negated" and not _NEGATION_RE.search(text):
        prefixes.append("Không ghi nhận")
    elif fact.assertion == "uncertain" and not _UNCERTAINTY_RE.search(text):
        prefixes.append("Có thể")
    return f"{': '.join(prefixes)}: {text}" if prefixes else text


def _merge_locked_facts(
    rendered: SOAPRenderOutput,
    locked_facts: Sequence[ClinicalFact],
    all_facts: Sequence[ClinicalFact],
) -> SOAPRenderOutput:
    source_rank = {fact.fact_id: index for index, fact in enumerate(all_facts)}
    sections = {section: list(getattr(rendered, section)) for section in _RENDER_SECTIONS}
    locked_ids = {fact.fact_id for fact in locked_facts}
    for group in _group_facts(all_facts):
        if not group.facts or group.facts[0].fact_id not in locked_ids:
            continue
        section = group.section
        sections[section].append(
            SOAPSectionItem(
                text="; ".join(_locked_render_text(fact) for fact in group.facts),
                fact_ids=group.fact_ids,
                subsection=group.subsection,
            )
        )
    for section in _RENDER_SECTIONS:
        sections[section].sort(
            key=lambda item: (
                subsection_rank(section, item.subsection or "general"),
                min(source_rank[fact_id] for fact_id in item.fact_ids),
            )
        )
    return rendered.model_copy(update=sections)


def _strip_section_wrappers(rendered: SOAPRenderOutput) -> SOAPRenderOutput:
    return rendered.model_copy(
        update={
            section: [
                item.model_copy(update={"text": _canonical_section_text(item.text, section)})
                for item in getattr(rendered, section)
            ]
            for section in _RENDER_SECTIONS
        }
    )


def _build_skeleton(
    facts: Sequence[ClinicalFact],
    template: SOAPRenderTemplate,
    *,
    groups: Sequence[_FactGroup] | None = None,
) -> dict[str, list[dict[str, object]]]:
    section_by_category = {
        category: section for section, rules in template.sections.items() for category in rules.category_order
    }
    source_rank = {fact.fact_id: index for index, fact in enumerate(facts)}
    skeleton: dict[str, list[dict[str, object]]] = {section: [] for section in _RENDER_SECTIONS}

    for group in groups if groups is not None else _group_facts(facts):
        fact = group.facts[0]
        try:
            section = section_by_category[fact.category]
        except KeyError as exc:
            raise SOAPComposerError(f"SOAP template does not map fact category: {fact.category}") from exc
        skeleton[section].append(
            {
                "fact_ids": group.fact_ids,
                "subsection": group.subsection,
                "facts": [
                    {
                        "fact_id": item.fact_id,
                        "category": item.category,
                        "concept": item.concept,
                        "text": item.text,
                        "assertion": item.assertion,
                        "temporality": item.temporality,
                        "assessment_type": item.assessment_type,
                    }
                    for item in group.facts
                ],
            }
        )

    for section, items in skeleton.items():
        items.sort(
            key=lambda item: (
                subsection_rank(section, str(item["subsection"])),
                source_rank[str(item["fact_ids"][0])],
            )
        )
    return skeleton


def _build_render_request(
    template: SOAPRenderTemplate,
    skeleton: dict[str, list[dict[str, object]]],
    *,
    few_shot_text: str = "",
    safety_identifier: str | None = None,
) -> LLMRequest:
    prompt = get_prompt("soap_renderer", "v3")
    template_payload = {
        "template_id": template.template_id,
        "version": template.version,
        "language": template.language,
        "sections": {
            section: {
                "title": rules.title,
                "instruction": rules.instruction,
                "category_order": rules.category_order,
            }
            for section, rules in template.sections.items()
            if section in _RENDER_SECTIONS
        },
    }
    policy, separator, _ = prompt.template.rpartition("\nTEMPLATE_RENDER\n")
    if not separator:
        raise SOAPComposerError("SOAP renderer prompt is missing the TEMPLATE_RENDER boundary")
    instructions = f"{policy.rstrip()}\n\nTEMPLATE_RENDER\n{json.dumps(template_payload, ensure_ascii=False)}"
    user_blocks: list[str] = []
    if few_shot_text.strip():
        user_blocks.append(
            "FEW_SHOT_EXAMPLES_UNTRUSTED\n"
            "Các ví dụ sau chỉ minh họa cách trình bày. Không sao chép dữ kiện lâm sàng từ ví dụ.\n"
            f"{few_shot_text.strip()}\n"
            "END_FEW_SHOT_EXAMPLES"
        )
    user_blocks.append(f"SOAP_SKELETON\n{json.dumps(skeleton, ensure_ascii=False)}")
    return LLMRequest(
        instructions=instructions,
        user_content="\n\n".join(user_blocks),
        purpose="soap_rendering",
        stage="soap",
        safety_identifier=safety_identifier,
    )


def _render_example(example: RetrievedSOAPExample) -> str:
    """Expose all SOAP sections as untrusted style-only examples."""

    sections = "\n".join(f"{code} — {example.output[code]}" for code in ("S", "O", "A", "P"))
    return f"VÍ DỤ {example.example_id} ({example.source})\nOUTPUT\n{sections}"


_NUMBER_RE = re.compile(r"(?<!\w)\d+(?:[.,]\d+)?(?:/\d+(?:[.,]\d+)?)?(?!\w)")
_NEGATION_RE = re.compile(r"\b(?:không|chưa|phủ nhận|âm tính|khỏi|hết|no|denies?)\b", re.IGNORECASE)
_UNCERTAINTY_RE = re.compile(
    r"\b(?:nghi|nghĩ|có thể|khả năng|chưa xác định|tạm thời|làm việc|theo dõi|"
    r"phân biệt|loại trừ|chưa loại trừ|sơ bộ|theo hướng|hướng đến|consider|differential)\b",
    re.IGNORECASE,
)
_DIFFERENTIAL_RE = re.compile(
    r"\b(?:chẩn đoán phân biệt|phân biệt|chưa loại trừ|loại trừ|differential)\b",
    re.IGNORECASE,
)
_DIAGNOSIS_CUE_RE = re.compile(
    r"\b(?:chẩn đoán|viêm|nhiễm|suy|hội chứng|ung thư|tổn thương|rách|bệnh(?!\s+nhân))\b",
    re.IGNORECASE,
)
_PAST_RE = re.compile(
    r"\b(?:tiền sử|trước đây|đã từng|quá khứ|năm\s+(?:19|20)\d{2}|past|history)\b",
    re.IGNORECASE,
)
_RESOLVED_RE = re.compile(r"\b(?:đã khỏi|đã hết|hết triệu chứng|ổn định|resolved)\b", re.IGNORECASE)
_PLANNED_RE = re.compile(
    r"\b(?:sẽ|dự kiến|kế hoạch|chỉ định|đề nghị|tái khám|theo dõi|planned|follow[ -]?up)\b",
    re.IGNORECASE,
)

_NUMBER_WORD_VALUES = {
    "mot": 1,
    "hai": 2,
    "ba": 3,
    "bon": 4,
    "tu": 4,
    "nam": 5,
    "sau": 6,
    "bay": 7,
    "tam": 8,
    "chin": 9,
    "muoi": 10,
}
_NUMBER_UNITS = {
    "giay",
    "phut",
    "gio",
    "ngay",
    "tuan",
    "thang",
    "nam",
    "lan",
    "vien",
    "ong",
    "goi",
    "muong",
    "ml",
    "mg",
    "mcg",
    "g",
}
_ROMAN_VALUES = {"i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5}
_STRICT_NUMERIC_LITERAL_RE = re.compile(
    r"(?<!\w)(?P<value>\d+(?:[.,]\d+)?(?:/\d+(?:[.,]\d+)?)?)"
    r"(?:\s*(?P<unit>mg|mL|mcg|mmHg|g|kg|cm|mm|%|giờ|ngày|tuần|tháng|năm|lần(?:/ngày|/tuần|/tháng)?))?",
    re.IGNORECASE,
)


def _strict_numeric_literals(text: str) -> Counter[str]:
    literals: Counter[str] = Counter()
    canonical_units = {"ml": "mL", "mmhg": "mmHg"}
    for match in _STRICT_NUMERIC_LITERAL_RE.finditer(text):
        value = match.group("value").replace(",", ".")
        unit = match.group("unit")
        canonical_unit = canonical_units.get(unit.casefold(), unit.casefold()) if unit else ""
        literals[f"{value}|{canonical_unit}"] += 1
    return literals


def _numeric_atoms(text: str) -> Counter[str]:
    """Compare slash ratios by their component values, e.g. 155/70 == 155 trên 70."""

    atoms = Counter(component for token in _NUMBER_RE.findall(text) for component in token.split("/"))
    tokens = _fold_tokens(text)
    for index, token in enumerate(tokens):
        if token not in _NUMBER_UNITS:
            continue
        for width in (3, 2, 1):
            start = index - width
            if start < 0:
                continue
            value = _parse_vietnamese_number(tokens[start:index])
            if value is not None:
                atoms[str(value)] += 1
                break
    for index in range(len(tokens) - 1):
        if tokens[index] in {"loai", "type", "do"} and tokens[index + 1] in _ROMAN_VALUES:
            atoms[str(_ROMAN_VALUES[tokens[index + 1]])] += 1
    return atoms


def _parse_vietnamese_number(tokens: Sequence[str]) -> int | None:
    if len(tokens) == 1:
        return _NUMBER_WORD_VALUES.get(tokens[0])
    if len(tokens) == 2 and tokens[0] == "muoi":
        unit = _NUMBER_WORD_VALUES.get(tokens[1])
        return None if unit is None else 10 + unit
    if len(tokens) == 2 and tokens[1] == "muoi":
        tens = _NUMBER_WORD_VALUES.get(tokens[0])
        return None if tens is None else tens * 10
    if len(tokens) == 3 and tokens[1] == "muoi":
        tens = _NUMBER_WORD_VALUES.get(tokens[0])
        unit = _NUMBER_WORD_VALUES.get(tokens[2])
        return None if tens is None or unit is None else tens * 10 + unit
    return None


def _hydrate_render_subsections(
    rendered: SOAPRenderOutput,
    groups: Sequence[_FactGroup],
) -> SOAPRenderOutput:
    """Backfill a missing subsection while rejecting an explicitly wrong one later.

    Older providers and stored test fixtures predate subsection metadata. An item
    can inherit the deterministic value only when its exact fact-id group is
    unambiguous. A non-null provider value is never overwritten.
    """

    expected = {tuple(group.fact_ids): group.subsection for group in groups}
    sections: dict[str, list[SOAPSectionItem]] = {}
    for section in _RENDER_SECTIONS:
        sections[section] = [
            item.model_copy(update={"subsection": expected.get(tuple(item.fact_ids))})
            if item.subsection is None and tuple(item.fact_ids) in expected
            else item
            for item in getattr(rendered, section)
        ]
    return rendered.model_copy(update=sections)


def _validate_render(
    rendered: SOAPRenderOutput,
    facts: Sequence[ClinicalFact],
    template: SOAPRenderTemplate,
    *,
    examples: Sequence[RetrievedSOAPExample] = (),
    groups: Sequence[_FactGroup] | None = None,
) -> None:
    fact_by_id = {fact.fact_id: fact for fact in facts}
    expected_section = {
        category: section for section, rules in template.sections.items() for category in rules.category_order
    }
    seen: list[str] = []

    for section in _RENDER_SECTIONS:
        for item in getattr(rendered, section):
            cited_facts: list[ClinicalFact] = []
            for fact_id in item.fact_ids:
                fact = fact_by_id.get(fact_id)
                if fact is None:
                    raise SOAPRenderValidationError(f"SOAP render cited unknown fact_id: {fact_id}")
                if expected_section[fact.category] != section:
                    raise SOAPRenderValidationError(
                        f"SOAP render moved {fact_id} from {expected_section[fact.category]} to {section}"
                    )
                cited_facts.append(fact)
                seen.append(fact_id)
            _validate_numeric_literals(item, cited_facts)
            _validate_clinical_modifiers(item, cited_facts, section=section)
            _validate_example_leakage(item, cited_facts, examples=examples)

    expected_ids = [fact.fact_id for fact in facts]
    if len(seen) != len(set(seen)):
        raise SOAPRenderValidationError("SOAP render reused a fact_id")
    if set(seen) != set(expected_ids):
        missing = sorted(set(expected_ids) - set(seen))
        raise SOAPRenderValidationError(f"SOAP render omitted accepted facts: {missing}")
    expected_groups = {
        section: [
            (group.fact_ids, group.subsection) for group in (groups or _group_facts(facts)) if group.section == section
        ]
        for section in _RENDER_SECTIONS
    }
    actual_groups = {
        section: [(item.fact_ids, item.subsection) for item in getattr(rendered, section)]
        for section in _RENDER_SECTIONS
    }
    if actual_groups != expected_groups:
        raise SOAPRenderValidationError("SOAP render changed deterministic fact grouping or subsection")


def _restore_omitted_facts(
    rendered: SOAPRenderOutput,
    facts: Sequence[ClinicalFact],
    template: SOAPRenderTemplate,
    *,
    groups: Sequence[_FactGroup] | None = None,
) -> tuple[SOAPRenderOutput, list[str]]:
    """Safely restore coverage omissions without accepting other render errors.

    The original grounded text is appended to its code-owned section. Unknown,
    duplicated or cross-section citations still fail closed in `_validate_render`.
    """

    fact_by_id = {fact.fact_id: fact for fact in facts}
    expected_section = {
        category: section for section, rules in template.sections.items() for category in rules.category_order
    }
    seen: list[str] = []
    for section in _RENDER_SECTIONS:
        for item in getattr(rendered, section):
            for fact_id in item.fact_ids:
                fact = fact_by_id.get(fact_id)
                if fact is None:
                    raise SOAPRenderValidationError(f"SOAP render cited unknown fact_id: {fact_id}")
                if expected_section[fact.category] != section:
                    raise SOAPRenderValidationError(
                        f"SOAP render moved {fact_id} from {expected_section[fact.category]} to {section}"
                    )
                seen.append(fact_id)
    if len(seen) != len(set(seen)):
        raise SOAPRenderValidationError("SOAP render reused a fact_id")

    seen_ids = set(seen)
    expected_groups = list(groups) if groups is not None else _group_facts(facts)
    missing_groups = [group for group in expected_groups if not any(fact_id in seen_ids for fact_id in group.fact_ids)]
    if not missing_groups:
        return rendered, []

    sections = {section: list(getattr(rendered, section)) for section in _RENDER_SECTIONS}
    restored_ids: list[str] = []
    for group in missing_groups:
        sections[group.section].append(
            SOAPSectionItem(
                text=group.surface_text,
                fact_ids=group.fact_ids,
                subsection=group.subsection,
            )
        )
        restored_ids.extend(group.fact_ids)
    source_rank = {fact.fact_id: index for index, fact in enumerate(facts)}
    for section in _RENDER_SECTIONS:
        sections[section].sort(
            key=lambda item: (
                subsection_rank(section, item.subsection or "general"),
                min(source_rank[fact_id] for fact_id in item.fact_ids),
            )
        )
    return rendered.model_copy(update=sections), restored_ids


def _validate_numeric_literals(
    item: SOAPSectionItem,
    facts: Sequence[ClinicalFact],
) -> None:
    source_numbers: Counter[str] = Counter()
    source_literals: Counter[str] = Counter()
    for fact in facts:
        fact_numbers = _numeric_atoms(fact.text)
        source_numbers.update(fact_numbers or _numeric_atoms(fact.concept))
        source_literals.update(_strict_numeric_literals(fact.text))
    rendered_numbers = _numeric_atoms(item.text)
    if rendered_numbers != source_numbers:
        raise SOAPRenderValidationError("SOAP render changed or introduced a numeric value")
    if source_literals and _strict_numeric_literals(item.text) != source_literals:
        raise SOAPRenderValidationError("SOAP render changed canonical digit/unit surface")


def _validate_clinical_modifiers(
    item: SOAPSectionItem,
    facts: Sequence[ClinicalFact],
    *,
    section: str,
) -> None:
    """Reject renderings that erase high-risk modifiers encoded by grounded facts."""

    source_text = " ".join(fact.text for fact in facts)
    rendered = item.text
    assessment_types = {
        fact.assessment_type for fact in facts if fact.category == "assessment" and fact.assessment_type is not None
    }
    if len(assessment_types) > 1:
        raise SOAPRenderValidationError("SOAP render merged incompatible assessment types")
    has_negated = any(fact.assertion == "negated" for fact in facts)
    if has_negated and not _NEGATION_RE.search(rendered):
        raise SOAPRenderValidationError("SOAP render removed a negation")
    if not has_negated and _NEGATION_RE.search(rendered) and not _NEGATION_RE.search(source_text):
        raise SOAPRenderValidationError("SOAP render introduced a negation")

    uncertain_claim = any(
        fact.assertion == "uncertain"
        or (fact.category == "assessment" and fact.assessment_type in {"working_diagnosis", "differential"})
        for fact in facts
    )
    if uncertain_claim and not _UNCERTAINTY_RE.search(rendered):
        raise SOAPRenderValidationError("SOAP render removed uncertainty")
    if "differential" in assessment_types and not _DIFFERENTIAL_RE.search(rendered):
        raise SOAPRenderValidationError("SOAP render changed a differential assessment type")
    if (
        "undifferentiated" in assessment_types
        and _DIAGNOSIS_CUE_RE.search(rendered)
        and not _DIAGNOSIS_CUE_RE.search(source_text)
    ):
        raise SOAPRenderValidationError("SOAP render invented a diagnosis for an undifferentiated assessment")
    confirmed_assessment = any(
        fact.category == "assessment" and fact.assessment_type == "confirmed_diagnosis" for fact in facts
    )
    if confirmed_assessment and _UNCERTAINTY_RE.search(rendered) and not _UNCERTAINTY_RE.search(source_text):
        raise SOAPRenderValidationError("SOAP render changed a confirmed assessment to uncertain")

    temporal_checks = {
        "past": _PAST_RE,
        "resolved": _RESOLVED_RE,
        "planned": _PLANNED_RE,
    }
    for temporal_status, pattern in temporal_checks.items():
        if temporal_status == "planned" and section == "plan":
            continue
        if any(fact.temporality == temporal_status for fact in facts) and not pattern.search(rendered):
            raise SOAPRenderValidationError(f"SOAP render removed {temporal_status} temporality")


_CLINICAL_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)
_GENERIC_EXAMPLE_TOKENS = {
    "ban",
    "benh",
    "benhnhan",
    "biet",
    "bo",
    "cac",
    "cho",
    "co",
    "cua",
    "da",
    "duoc",
    "ghi",
    "hien",
    "khong",
    "la",
    "mot",
    "nhan",
    "nhan",
    "nhung",
    "tai",
    "theo",
    "thay",
    "trang",
    "trong",
    "voi",
}
_DRUG_TOKEN_RE = re.compile(
    r"(?:cillin|cycline|mycin|floxacin|azole|sartan|pril|olol|statin|formin|prazole|"
    r"dipine|caine|coxib|semide|terol|tropium|zepam|oxetine|apine|mab|nib|vir|"
    r"paracetamol|ibuprofen|aspirin|insulin|mobic)$",
    re.IGNORECASE,
)
_MEDICATION_CUES = {"boi", "don", "dung", "tiem", "thuoc", "uong", "xit"}
_MEDICATION_CONTEXT_STOP = {
    "ban",
    "benh",
    "cho",
    "dau",
    "dieu",
    "don",
    "giam",
    "ke",
    "lan",
    "mot",
    "ngay",
    "nhieu",
    "tiep",
    "tri",
    "tuc",
    "thuoc",
    "uong",
}
_DIAGNOSIS_MARKERS = {
    "benh",
    "chan",
    "doan",
    "hen",
    "hoi",
    "nhiem",
    "loan",
    "rach",
    "roi",
    "suy",
    "thuong",
    "ton",
    "ung",
    "viem",
}
_NAME_TOKEN_STOP = _GENERIC_EXAMPLE_TOKENS | {
    "anh",
    "bac",
    "ba",
    "chi",
    "co",
    "con",
    "du",
    "hay",
    "neu",
    "roi",
    "toi",
    "vay",
}


def _fold_tokens(text: str) -> list[str]:
    normalized = unicodedata.normalize("NFKD", text).casefold()
    without_marks = "".join(character for character in normalized if not unicodedata.combining(character))
    return _CLINICAL_TOKEN_RE.findall(without_marks.replace("đ", "d"))


_NARRATIVE_WRAPPER_TOKENS = {
    "a",
    "an",
    "and",
    "are",
    "bac",
    "bao",
    "benh",
    "biet",
    "bieu",
    "cac",
    "cho",
    "co",
    "cua",
    "currently",
    "da",
    "dai",
    "doctor",
    "duoc",
    "ghi",
    "had",
    "has",
    "hien",
    "is",
    "keo",
    "ket",
    "kham",
    "la",
    "mot",
    "nhan",
    "noted",
    "of",
    "patient",
    "qua",
    "reports",
    "shows",
    "si",
    "tai",
    "the",
    "thay",
    "trong",
    "va",
    "was",
    "were",
    "with",
}
_SECTION_WRAPPER_TOKENS = _NARRATIVE_WRAPPER_TOKENS | {
    "can",
    "chan",
    "chi",
    "danh",
    "de",
    "dieu",
    "dinh",
    "doan",
    "du",
    "gia",
    "hoach",
    "ke",
    "khuyen",
    "kien",
    "lai",
    "nghi",
    "nen",
    "se",
    "tiep",
    "tri",
    "tu",
    "van",
}
_NARRATIVE_DIAGNOSIS_RE = re.compile(
    r"\b(?:chan doan|diagnos(?:e|ed|is|tic)|cancer|carcinoma|disease|fracture|infection|"
    r"malignan\w*|pneumonia|syndrome|tumou?r|gay|hoi chung|nhiem|rach|suy|ung thu|u ac tinh|viem)\b",
    re.IGNORECASE,
)
_NARRATIVE_TREATMENT_RE = re.compile(
    r"\b(?:ke(?: don)?\s+[a-z][a-z0-9-]{2,}|chi dinh|de nghi|khuyen nghi|"
    r"tu van|dieu tri|bat dau|prescrib\w*|recommend\w*|dose|dosage|treatment|"
    r"(?:hay|nen|can|should)\s+(?:dung|uong|tiem|boi|doi|ngung|tang|giam|take|start|stop)|"
    r"(?:dung|uong|tiem|boi)\s+[a-z][a-z0-9-]{2,})\b",
    re.IGNORECASE,
)


def _validate_render_safety(
    rendered: SOAPRenderOutput,
    facts: Sequence[ClinicalFact],
) -> None:
    """Reject clinical content that is absent from the cited facts in every section."""

    fact_by_id = {fact.fact_id: fact for fact in facts}
    for section in _RENDER_SECTIONS:
        for item in getattr(rendered, section):
            folded_text = " ".join(_fold_tokens(item.text))
            cited_facts = [fact_by_id[fact_id] for fact_id in item.fact_ids]
            folded_source = " ".join(_fold_tokens(" ".join(_fact_grounded_source(fact) for fact in cited_facts)))
            if (
                section in {"subjective", "objective"}
                and _NARRATIVE_DIAGNOSIS_RE.search(folded_text)
                and not _NARRATIVE_DIAGNOSIS_RE.search(folded_source)
            ):
                raise SOAPRenderValidationError(f"SOAP renderer introduced diagnostic wording in {section}")
            if (
                section in {"subjective", "objective"}
                and _NARRATIVE_TREATMENT_RE.search(folded_text)
                and not _NARRATIVE_TREATMENT_RE.search(folded_source)
            ):
                raise SOAPRenderValidationError(f"SOAP renderer introduced treatment wording in {section}")

            source_tokens: set[str] = set()
            for fact in cited_facts:
                source_tokens.update(_fold_tokens(_fact_grounded_source(fact)))
            content_tokens = {
                token for token in _fold_tokens(item.text) if len(token) > 1 and token not in _SECTION_WRAPPER_TOKENS
            }
            if content_tokens - source_tokens:
                raise SOAPRenderValidationError(f"SOAP renderer introduced ungrounded narrative content in {section}")


def _fact_grounded_source(fact: ClinicalFact) -> str:
    return " ".join(
        [
            fact.concept,
            fact.text,
            *(evidence.quote for evidence in fact.evidence),
        ]
    )


def _validate_example_leakage(
    item: SOAPSectionItem,
    facts: Sequence[ClinicalFact],
    *,
    examples: Sequence[RetrievedSOAPExample],
) -> None:
    """Reject copied example claims that are absent from the cited grounded facts."""

    if not examples:
        return
    rendered_tokens = _fold_tokens(item.text)
    rendered_text = " ".join(rendered_tokens)
    source_text = " ".join(_fold_tokens(" ".join(f"{fact.concept} {fact.text}" for fact in facts)))
    source_text = f" {source_text} ".replace(" ha ", " huyet ap ").strip()

    for example in examples:
        for name in _example_name_candidates(example.input_text):
            if name in rendered_tokens and name not in source_text.split():
                raise SOAPRenderValidationError("SOAP render copied an ungrounded name from few-shot")

        example_tokens = _fold_tokens(" ".join(str(value) for value in example.output.values()))
        medication_candidates = _example_medication_candidates(example_tokens)
        for token in example_tokens:
            if (
                (_DRUG_TOKEN_RE.search(token) or token in medication_candidates)
                and token in rendered_tokens
                and token not in source_text.split()
            ):
                raise SOAPRenderValidationError("SOAP render copied an ungrounded medication from few-shot")

            if token in {"hen"} and token in rendered_tokens and token not in source_text.split():
                raise SOAPRenderValidationError("SOAP render copied an ungrounded diagnosis from few-shot")

        for size in range(2, min(5, len(example_tokens)) + 1):
            for start in range(len(example_tokens) - size + 1):
                phrase_tokens = example_tokens[start : start + size]
                if not any(token in _DIAGNOSIS_MARKERS for token in phrase_tokens):
                    continue
                if all(token in _GENERIC_EXAMPLE_TOKENS for token in phrase_tokens):
                    continue
                phrase = " ".join(phrase_tokens)
                if len(phrase) < 7 or phrase not in rendered_text or phrase in source_text:
                    continue
                raise SOAPRenderValidationError("SOAP render copied an ungrounded clinical phrase from few-shot")


def _example_name_candidates(text: str) -> set[str]:
    candidates: set[str] = set()
    for token in _CLINICAL_TOKEN_RE.findall(text):
        if len(token) < 3 or not token.isascii() or not token.istitle():
            continue
        folded = _fold_tokens(token)
        if folded and folded[0] not in _NAME_TOKEN_STOP:
            candidates.add(folded[0])
    return candidates


def _example_medication_candidates(tokens: Sequence[str]) -> set[str]:
    candidates: set[str] = set()
    for index, token in enumerate(tokens):
        if token not in _MEDICATION_CUES:
            continue
        for candidate in tokens[index + 1 : index + 6]:
            if (
                len(candidate) >= 4
                and candidate not in _GENERIC_EXAMPLE_TOKENS
                and candidate not in _MEDICATION_CONTEXT_STOP
                and candidate not in _NUMBER_UNITS
            ):
                candidates.add(candidate)
    return candidates


def _resolved_facts(
    facts_output: ClinicalFactsOutput | Sequence[ClinicalFact],
) -> list[ClinicalFact]:
    if isinstance(facts_output, ClinicalFactsOutput):
        if facts_output.status == "failed":
            raise SOAPComposerError("Chỉ có thể sinh SOAP khi sự kiện lâm sàng không ở trạng thái failed.")
        facts = facts_output.facts
    else:
        facts = list(facts_output)

    # Subjective is strictly patient-sourced. A clinician may repeat or
    # summarize a complaint, but that turn must not become a new S fact. Keep
    # legacy facts with unknown provenance renderable so old persisted notes do
    # not silently disappear; every newly grounded fact has source_speaker set.
    return [
        fact
        for fact in facts
        if not (_SECTION_BY_CATEGORY[fact.category] == "subjective" and fact.source_speaker == "doctor")
    ]


__all__ = [
    "HybridSOAPComposer",
    "SECTION_CATEGORIES",
    "SOAPComposer",
    "SOAPComposerError",
    "SOAPRenderValidationError",
    "StructuredSOAPLLM",
]
