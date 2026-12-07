import pytest

from src.extraction.event_models import CandidateEventsLLMOutput
from src.extraction.grounding import resolve_and_ground_clinical_events
from src.transcript import normalize_transcript
from src.workflow.nodes.event_extractor import extract_clinical_events_node
from src.workflow.nodes.routing import route_clinical_events_node


@pytest.mark.asyncio
async def test_event_node_populates_only_canonical_output_before_routing():
    raw = "BN: Tôi ho."
    normalization = normalize_transcript(raw)
    candidates = CandidateEventsLLMOutput.model_validate(
        {
            "turns": [
                {
                    "turn_index": 0,
                    "events": [
                        {
                            "evidence_quote": "ho",
                            "event_type": "symptom",
                            "polarity": "affirmed",
                            "temporal_status": "active",
                            "verification_status": None,
                            "qualifiers": [],
                        }
                    ],
                    "unresolved_quotes": [],
                }
            ]
        }
    )

    class Extractor:
        async def extract(self, transcript, normalization):
            return resolve_and_ground_clinical_events(candidates, transcript, normalization)

    result = await extract_clinical_events_node(
        {"transcript": raw, "normalization": normalization},
        extractor=Extractor(),
    )

    assert result["extraction_schema_version"] == "2.3"
    assert result["clinical_events"].events[0].event_type == "symptom"
    assert "clinical_facts" not in result

    routed = await route_clinical_events_node(result)

    assert routed["clinical_facts"].facts[0].category == "symptom"
    assert routed["clinical_facts"].facts[0].fact_id == result["clinical_events"].events[0].event_id
