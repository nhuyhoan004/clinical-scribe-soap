from src.models.database import NoteVersion, Recording, TranscriptUtterance
from src.services.note_review import build_note_source_map


def test_source_map_exposes_code_owned_audio_ranges(
    db_session,
    user_factory,
    encounter_factory,
    transcript_factory,
    note_factory,
):
    doctor = user_factory()
    encounter = encounter_factory(doctor)
    recording = Recording(
        encounter_id=encounter.id,
        uploaded_by_user_id=doctor.id,
        storage_uri="/tmp/source-audio.wav",
    )
    db_session.add(recording)
    db_session.commit()

    transcript = transcript_factory(
        encounter,
        content="Bệnh nhân: Tôi ho khan 3 ngày.\nBác sĩ: Họng đỏ.",
    )
    transcript.recording_id = recording.id
    note = note_factory(encounter, doctor)
    note.source_transcript_id = transcript.id
    db_session.add_all(
        [
            TranscriptUtterance(
                transcript_id=transcript.id,
                utterance_id="u-patient-1",
                ordinal=0,
                text="Tôi ho khan",
                start_ms=100,
                end_ms=800,
                speaker_cluster_id="speaker-patient",
                role="patient",
                attribution_status="attributed",
                first_word_ordinal=0,
                last_word_ordinal=2,
            ),
            TranscriptUtterance(
                transcript_id=transcript.id,
                utterance_id="u-patient-2",
                ordinal=1,
                text="3 ngày",
                start_ms=900,
                end_ms=1600,
                speaker_cluster_id="speaker-patient",
                role="patient",
                attribution_status="ambiguous",
                first_word_ordinal=3,
                last_word_ordinal=4,
            ),
            TranscriptUtterance(
                transcript_id=transcript.id,
                utterance_id="u-caregiver",
                ordinal=2,
                text="Đúng vậy",
                start_ms=1700,
                end_ms=2000,
                speaker_cluster_id="speaker-caregiver",
                role="caregiver",
                attribution_status="attributed",
                first_word_ordinal=5,
                last_word_ordinal=6,
            ),
            TranscriptUtterance(
                transcript_id=transcript.id,
                utterance_id="u-doctor",
                ordinal=3,
                text="Họng đỏ",
                start_ms=2100,
                end_ms=3000,
                speaker_cluster_id="speaker-doctor",
                role="doctor",
                attribution_status="attributed",
                first_word_ordinal=7,
                last_word_ordinal=8,
            ),
            NoteVersion(
                note_id=note.id,
                created_by_user_id=doctor.id,
                version_number=1,
                content_snapshot={
                    "soap_structured": {
                        "subjective": [{"text": "Ho khan 3 ngày", "fact_ids": ["fact-1"]}],
                    },
                    "clinical_facts": [
                        {
                            "fact_id": "fact-1",
                            "evidence": [{"turn_index": 0, "quote": "ho khan 3 ngày"}],
                        }
                    ],
                    "transcript_turns": [
                        {"turn_index": 0, "speaker": "patient", "text": "Tôi ho khan 3 ngày."},
                        {"turn_index": 1, "speaker": "doctor", "text": "Họng đỏ."},
                    ],
                },
            ),
        ]
    )
    db_session.commit()

    source_map = build_note_source_map(db_session, note.id)

    assert source_map.recording_id == recording.id
    assert source_map.turn_audio[0].start_ms == 100
    assert source_map.turn_audio[0].end_ms == 1600
    assert source_map.turn_audio[0].attribution_status == "ambiguous"
    assert source_map.turn_audio[1].start_ms == 2100
    assert source_map.turn_audio[1].end_ms == 3000
