"""Pruebas unitarias para HumanReviewService (HITL)."""

import pytest

from modules.models import (
    DocumentSource,
    Evidence,
    MasterDossier,
    Skill,
    VerificationState,
    WorkExperience,
)
from modules.review_service import HumanReviewService, ReviewAction


class TestHumanReviewService:
    """Pruebas del servicio de revisión humana, auditoría e invariantes."""

    def test_accept_candidate_with_evidence_promotes_to_verified(self):
        """Aceptar un candidato con evidencia previa y evaluador lo transiciona a 'verified'."""
        dossier = MasterDossier(dossier_id="d_rev_1")
        src = DocumentSource(document_id="doc_1", filename="cv.pdf", file_hash_sha256="hash1")
        dossier.add_source(src)

        sk = Skill(skill_id="sk_py", name="Python")
        sk.traceability.add_evidence(Evidence(document_id="doc_1", excerpt="Desarrollador Python"))
        dossier.add_skill(sk)

        service = HumanReviewService()
        decision = service.accept_candidate(
            dossier=dossier,
            entity_type="skill",
            entity_id="sk_py",
            reviewer="Auditor Senior",
            notes="Soporte documental consistente",
            verify_with_evidence=True,
        )

        assert decision.action == ReviewAction.ACCEPT
        assert decision.previous_status == VerificationState.PENDING_CONFIRMATION
        assert decision.new_status == VerificationState.VERIFIED
        assert sk.traceability.status == VerificationState.VERIFIED
        assert sk.traceability.validated_by == "Auditor Senior"
        assert sk.traceability.validation_notes == "Soporte documental consistente"

    def test_accept_without_evidence_fails_if_verify_requested(self):
        """Intentar transicionar a verified sin evidencias levanta ValueError y no muta el estado."""
        dossier = MasterDossier(dossier_id="d_rev_noev")
        sk = Skill(skill_id="sk_no_ev", name="Go")
        dossier.add_skill(sk)

        service = HumanReviewService()
        with pytest.raises(ValueError) as exc:
            service.accept_candidate(
                dossier=dossier,
                entity_type="skill",
                entity_id="sk_no_ev",
                reviewer="Auditor",
                verify_with_evidence=True,
            )
        assert "carece de evidencias" in str(exc.value).lower()
        assert sk.traceability.status == VerificationState.PENDING_CONFIRMATION

    def test_accept_without_evidence_as_declared(self):
        """Aceptar con verify_with_evidence=False transiciona a 'declared' legítimamente."""
        dossier = MasterDossier(dossier_id="d_rev_decl")
        sk = Skill(skill_id="sk_decl", name="Liderazgo")
        dossier.add_skill(sk)

        service = HumanReviewService()
        decision = service.accept_candidate(
            dossier=dossier,
            entity_type="skill",
            entity_id="sk_decl",
            reviewer="Reclutador",
            notes="Afirmado verbalmente en entrevista",
            verify_with_evidence=False,
        )

        assert decision.new_status == VerificationState.DECLARED
        assert sk.traceability.status == VerificationState.DECLARED

    def test_reject_candidate_transitions_to_not_demonstrated(self):
        """Rechazar un candidato lo transiciona a 'not_demonstrated' conservando motivo."""
        dossier = MasterDossier(dossier_id="d_rev_rej")
        exp = WorkExperience(
            experience_id="exp_fake", company="Empresa Inexistente", position="CEO", start_date="2020"
        )
        dossier.add_experience(exp)

        service = HumanReviewService()
        decision = service.reject_candidate(
            dossier=dossier,
            entity_type="work_experience",
            entity_id="exp_fake",
            reviewer="Investigador",
            notes="No se encontró registro mercantil de la empresa",
        )

        assert decision.action == ReviewAction.REJECT
        assert decision.new_status == VerificationState.NOT_DEMONSTRATED
        assert exp.traceability.status == VerificationState.NOT_DEMONSTRATED

    def test_request_changes_preserves_pending_status(self):
        """Solicitar cambios preserva el estado 'pending_confirmation' con la nota de solicitud."""
        dossier = MasterDossier(dossier_id="d_rev_req")
        sk = Skill(skill_id="sk_pend", name="Rust")
        dossier.add_skill(sk)

        service = HumanReviewService()
        decision = service.request_changes(
            dossier=dossier,
            entity_type="skill",
            entity_id="sk_pend",
            reviewer="Líder Técnico",
            notes="Se solicita enlace a proyectos en GitHub",
        )

        assert decision.action == ReviewAction.REQUEST_CHANGES
        assert decision.new_status == VerificationState.PENDING_CONFIRMATION
        assert sk.traceability.status == VerificationState.PENDING_CONFIRMATION

    def test_audit_history_and_metadata_synchronization(self):
        """Comprueba que cada decisión se registra en el historial y se sincroniza en dossier.metadata."""
        dossier = MasterDossier(dossier_id="d_audit")
        sk = Skill(skill_id="sk_aud", name="SQL")
        dossier.add_skill(sk)

        service = HumanReviewService()
        service.request_changes(dossier, "skill", "sk_aud", reviewer="Rev 1", notes="Nota 1")
        service.reject_candidate(dossier, "skill", "sk_aud", reviewer="Rev 2", notes="Nota 2")

        history = service.get_history()
        assert len(history) == 2
        assert history[0].reviewer == "Rev 1"
        assert history[1].reviewer == "Rev 2"

        # Sincronización en metadata para persistencia en snapshot
        assert len(dossier.metadata["review_audit_log"]) == 2
        assert dossier.metadata["review_audit_log"][1]["new_status"] == "not_demonstrated"

    def test_missing_reviewer_raises_value_error(self):
        """Rechaza decisiones donde el reviewer esté vacío."""
        dossier = MasterDossier(dossier_id="d_empty_rev")
        sk = Skill(skill_id="sk_1", name="Python")
        dossier.add_skill(sk)

        service = HumanReviewService()
        with pytest.raises(ValueError):
            service.accept_candidate(dossier, "skill", "sk_1", reviewer="   ")

    def test_nonexistent_entity_raises_key_error(self):
        """Intentar auditar un ID inexistente levanta KeyError."""
        dossier = MasterDossier(dossier_id="d_empty")
        service = HumanReviewService()
        with pytest.raises(KeyError):
            service.accept_candidate(dossier, "skill", "nonexistent_id", reviewer="Auditor")
