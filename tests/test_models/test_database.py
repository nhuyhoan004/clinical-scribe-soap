from src.models.database import (
    AuditAction,
    AuditLog,
    Base,
    Icd10EmbeddingSet,
    Icd10EmbeddingView,
    Note,
    NoteIcdSuggestion,
    NoteMissingField,
    NoteStatus,
    User,
)


def test_schema_contains_all_tables():
    assert set(Base.metadata.tables) == {
        "users",
        "patients",
        # Sửa PHI gõ sai là tạo bản mới đè lên, không xoá — xem
        # `src/services/patients.py::snapshot_patient`.
        "patient_versions",
        "encounters",
        "recordings",
        "transcripts",
        "transcript_segments",
        "transcript_speaker_assignments",
        # BL-012: metadata tệp transcript tải lên. Tách khỏi `recordings` vì bảng đó
        # là file audio và admin đọc được metadata của nó — xem docs/evidence/BL-012.md.
        "transcript_uploads",
        # Từng từ riêng lẻ của transcript, dùng cho diarization alignment (PR #79 stt).
        "transcript_words",
        # Phát ngôn (utterance) và span theo speaker từ pipeline STT (PR #79 stt).
        "transcript_utterances",
        "transcript_speaker_spans",
        # Job xử lý STT bất đồng bộ (PR #79 stt).
        "stt_jobs",
        "notes",
        "note_versions",
        "icd_codes",
        "icd10_embedding_sets",
        "icd10_embedding_views",
        "note_icd_suggestions",
        "note_missing_fields",
        "audit_logs",
        "refresh_tokens",
    }


def test_icd10_embedding_schema_enforces_active_ready_and_unique_views():
    set_checks = {str(item.sqltext) for item in Icd10EmbeddingSet.__table__.constraints if hasattr(item, "sqltext")}
    view_checks = {str(item.sqltext) for item in Icd10EmbeddingView.__table__.constraints if hasattr(item, "sqltext")}
    assert "NOT active OR status = 'ready'" in set_checks
    assert "embedding_dimension = 1024" in set_checks
    assert "view_type IN ('canonical', 'alias', 'modifier')" in view_checks
    assert any(
        index.name == "uq_icd10_active_embedding_set" and index.unique for index in Icd10EmbeddingSet.__table__.indexes
    )
    assert any(
        constraint.name == "uq_icd10_embedding_views_set_view_key"
        for constraint in Icd10EmbeddingView.__table__.constraints
    )


def test_note_status_has_no_second_reviewer_step():
    assert [status.value for status in NoteStatus] == ["draft", "approved"]
    assert Note.__table__.c.status.type.enums == ["draft", "approved"]


def test_users_role_limited_to_clinician_and_admin():
    check = next(
        constraint
        for constraint in User.__table__.constraints
        if getattr(constraint, "name", None) == "ck_users_role_valid"
    )
    assert str(check.sqltext) == "role IN ('clinician', 'admin')"


def test_approved_note_must_carry_signoff_evidence():
    check = next(
        constraint
        for constraint in Note.__table__.constraints
        if getattr(constraint, "name", None) == "ck_notes_signoff_complete"
    )
    assert str(check.sqltext) == (
        "(status = 'approved') = (signed_by_user_id IS NOT NULL) AND (status = 'approved') = (signed_at IS NOT NULL)"
    )


def test_draft_note_cannot_carry_a_leftover_signature():
    # Ràng buộc phải khoá CẢ HAI CHIỀU: không chỉ approved-thiếu-chữ-ký, mà
    # cũng không cho draft giữ signed_by_user_id/signed_at sót lại từ trước.
    check = next(
        constraint
        for constraint in Note.__table__.constraints
        if getattr(constraint, "name", None) == "ck_notes_signoff_complete"
    )
    sql = str(check.sqltext)
    assert "(status = 'approved') = (signed_by_user_id IS NOT NULL)" in sql
    assert "(status = 'approved') = (signed_at IS NOT NULL)" in sql


def test_signature_cannot_be_erased_by_deleting_the_signing_user():
    signer_fk = next(
        foreign_key
        for foreign_key in Note.__table__.foreign_keys
        if foreign_key.constraint.name == "fk_notes_signed_by_user_id_users"
    )
    assert signer_fk.parent.name == "signed_by_user_id"
    assert signer_fk.target_fullname == "users.id"
    assert signer_fk.ondelete == "RESTRICT"


def test_signed_by_user_id_is_indexed():
    # RESTRICT trên xoá user -> Postgres seq-scan notes mỗi lần xoá nếu thiếu index.
    indexed_columns = {tuple(index.columns.keys()) for index in Note.__table__.indexes}
    assert ("signed_by_user_id",) in indexed_columns


def test_only_the_encounter_clinician_can_sign_its_note():
    constraint = next(
        constraint
        for constraint in Note.__table__.foreign_key_constraints
        if constraint.name == "fk_notes_encounter_signer_encounters"
    )
    assert tuple(constraint.column_keys) == ("encounter_id", "signed_by_user_id")
    assert [element.target_fullname for element in constraint.elements] == [
        "encounters.id",
        "encounters.clinician_id",
    ]


def test_note_icd_suggestions_references_icd_uuid_and_cascades_from_note():
    foreign_keys = {foreign_key.parent.name: foreign_key for foreign_key in NoteIcdSuggestion.__table__.foreign_keys}
    assert foreign_keys["icd_code_id"].target_fullname == "icd_codes.id"
    assert foreign_keys["icd_code_id"].ondelete == "RESTRICT"
    assert foreign_keys["note_id"].ondelete == "CASCADE"


def test_missing_field_acknowledgement_cannot_be_half_written():
    # Cùng luật hai chiều như `ck_notes_signoff_complete`: không cho "đã kiểm mà
    # không biết ai kiểm", và cũng không cho "có tên người kiểm mà chưa kiểm".
    check = next(
        constraint
        for constraint in NoteMissingField.__table__.constraints
        if getattr(constraint, "name", None) == "ck_note_missing_fields_acknowledgement_complete"
    )
    assert str(check.sqltext) == "(acknowledged_at IS NULL) = (acknowledged_by_user_id IS NULL)"


def test_missing_fields_cascade_from_note_but_keep_the_checker():
    foreign_keys = {foreign_key.parent.name: foreign_key for foreign_key in NoteMissingField.__table__.foreign_keys}
    assert foreign_keys["note_id"].ondelete == "CASCADE"
    # Dấu vết một người đã kiểm gì thì không mất theo lệnh xoá tài khoản.
    assert foreign_keys["acknowledged_by_user_id"].ondelete == "RESTRICT"


def test_one_checklist_row_per_field_per_note():
    unique = {
        tuple(constraint.columns.keys())
        for constraint in NoteMissingField.__table__.constraints
        if getattr(constraint, "name", None) == "uq_note_missing_fields_note_field"
    }
    assert ("note_id", "field") in unique


def test_users_requires_hashed_password():
    assert User.__table__.c.hashed_password.nullable is False


def test_audit_logs_only_hold_required_phi_free_fields():
    columns = set(AuditLog.__table__.c.keys())
    assert {
        "actor_user_id",
        "action",
        "target_type",
        "target_id",
        "note_id",
        "ip_address",
        "changed_fields",
        "payload_hash",
        "created_at",
    } <= columns
    # `changed_fields` được giữ lại vì nó chỉ chứa TÊN mục (CHECK ép điều đó);
    # ba cột kia mới là chỗ chứa giá trị tự do và phải biến mất.
    assert not {"before_state", "after_state", "request_metadata"} & columns
    assert [action.value for action in AuditAction] == [
        # Thêm tên mới ở đây thì phải kèm migration nới `ck_audit_logs_action_valid`
        # (revision 20260813_10 làm việc đó cho `patient.create`) — không có nó thì
        # CHECK của CSDL từ chối dòng audit và request đổ ở đúng chỗ khó đoán nhất.
        "patient.create",
        "encounter.create",
        "agent.run",
        "agent.guardrail.out_of_scope",
        "agent.guardrail.diagnosis_treatment",
        "agent.guardrail.prompt_injection",
        "agent.guardrail.failure",
        "note.edit",
        "note.delete",
        "icd.approve",
        "icd.reject",
        "icd.add_manual",
        "note.sign",
        "note.export_pdf",
        "auth.login_succeeded",
        "auth.login_failed",
        "auth.login_locked",
        "auth.logout",
        "auth.refresh_reuse_detected",
        "system.migration",
        "user.create",
        "user.activate",
        "user.deactivate",
        "user.delete",
        "encounter.delete",
        "patient.edit",
        "transcript.speaker_mapping",
        "user.review_profile",
        "transcript.edit",
    ]


def test_audit_actor_uses_restrict_so_append_only_trigger_cannot_block_user_deletes():
    # SET NULL sẽ phát một UPDATE lên `audit_logs` và bị trigger append-only
    # từ chối, khiến mọi lệnh xoá user hỏng với lỗi khó hiểu.
    actor_fk = next(iter(AuditLog.__table__.c.actor_user_id.foreign_keys))
    assert actor_fk.ondelete == "RESTRICT"


def test_audit_log_has_actor_and_note_lookup_indexes():
    indexed_columns = {tuple(index.columns.keys()) for index in AuditLog.__table__.indexes}
    assert ("actor_user_id", "created_at") in indexed_columns
    assert ("note_id", "created_at") in indexed_columns


def test_notes_enforces_encounter_patient_and_transcript_encounter_invariants():
    composite_fks = {
        tuple(sorted(constraint.column_keys))
        for constraint in Note.__table__.foreign_key_constraints
        if len(constraint.columns) > 1
    }
    assert ("encounter_id", "patient_id") in composite_fks
    assert ("encounter_id", "source_transcript_id") in composite_fks
