"""Servicio de dominio para la revisión humana (Human-in-the-Loop - HITL) de candidatos del expediente."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
import hashlib
import logging
from typing import Any, Dict, List, Optional, Tuple
import uuid

from pydantic import BaseModel, ConfigDict, Field, model_validator

from modules.models.dossier import MasterDossier
from modules.models.traceability import VerificationState


class ReviewAction(str, Enum):
    """Acciones disponibles durante la revisión humana."""

    ACCEPT = "accept"
    REJECT = "reject"
    REQUEST_CHANGES = "request_changes"


def normalize_iso_timestamp(ts: Any) -> str:
    """Normaliza marcas temporales a formato ISO UTC canónico terminado en 'Z'."""
    if isinstance(ts, datetime):
        if ts.tzinfo is not None:
            ts_utc = ts.astimezone(timezone.utc)
        else:
            ts_utc = ts.replace(tzinfo=timezone.utc)
        iso = ts_utc.isoformat()
        if iso.endswith("+00:00"):
            iso = iso[:-6] + "Z"
        return iso
    if isinstance(ts, str):
        if ts.endswith("+00:00"):
            return ts[:-6] + "Z"
        return ts
    return str(ts)


def compute_decision_hash(
    decision_id: str,
    entity_type: str,
    entity_id: str,
    action: str,
    reviewer: str,
    timestamp_iso: str,
    previous_status: str,
    new_status: str,
    notes: Optional[str] = None,
    previous_hash: Optional[str] = None,
) -> str:
    """Calcula el hash SHA-256 criptográfico canónico de una decisión de auditoría."""
    prev = previous_hash or "GENESIS"
    note_val = notes or ""
    canonical_ts = normalize_iso_timestamp(timestamp_iso)
    canonical = (
        f"{prev}|{decision_id}|{entity_type}|{entity_id}|"
        f"{action}|{reviewer}|{canonical_ts}|{previous_status}|{new_status}|{note_val}"
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class ReviewDecision(BaseModel):
    """Registro inmutable de una decisión de auditoría humana con encadenamiento criptográfico."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    decision_id: str = Field(
        default_factory=lambda: f"dec_{uuid.uuid4().hex[:8]}",
        description="Identificador único de la decisión",
    )
    entity_type: str = Field(
        description="Tipo de entidad (identity, work_experience, education, certification, skill, project, achievement)",
    )
    entity_id: str = Field(
        description="Identificador de la entidad evaluada",
    )
    action: ReviewAction = Field(
        description="Acción dictaminada (accept, reject, request_changes)",
    )
    reviewer: str = Field(
        description="Nombre o identificador del evaluador humano",
    )
    timestamp: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        description="Momento exacto del dictamen",
    )
    previous_status: VerificationState = Field(
        description="Estado de verificación previo a la decisión",
    )
    new_status: VerificationState = Field(
        description="Nuevo estado de verificación resultante",
    )
    notes: Optional[str] = Field(
        default=None,
        description="Motivo, observaciones o justificación de la decisión",
    )
    previous_hash: Optional[str] = Field(
        default=None,
        description="Hash de la decisión previa en la cadena criptográfica de auditoría",
    )
    entry_hash: str = Field(
        default="",
        description="Hash SHA-256 inmutable de esta decisión",
    )

    @model_validator(mode="before")
    @classmethod
    def calculate_entry_hash(cls, data: Any) -> Any:
        if isinstance(data, dict):
            if not data.get("decision_id"):
                data["decision_id"] = f"dec_{uuid.uuid4().hex[:8]}"
            ts = data.get("timestamp") or datetime.now(timezone.utc)
            data["timestamp"] = ts
            ts_iso = ts.isoformat() if isinstance(ts, datetime) else str(ts)

            act = data.get("action")
            act_val = act.value if hasattr(act, "value") else str(act)

            prev_s = data.get("previous_status")
            prev_s_val = prev_s.value if hasattr(prev_s, "value") else str(prev_s)

            new_s = data.get("new_status")
            new_s_val = new_s.value if hasattr(new_s, "value") else str(new_s)

            if not data.get("entry_hash"):
                data["entry_hash"] = compute_decision_hash(
                    decision_id=data["decision_id"],
                    entity_type=str(data.get("entity_type", "")),
                    entity_id=str(data.get("entity_id", "")),
                    action=act_val,
                    reviewer=str(data.get("reviewer", "")),
                    timestamp_iso=ts_iso,
                    previous_status=prev_s_val,
                    new_status=new_s_val,
                    notes=data.get("notes"),
                    previous_hash=data.get("previous_hash"),
                )
        return data


class HumanReviewService:
    """Gestiona el flujo de aprobación, rechazo y solicitud de aclaraciones para candidatos del expediente."""

    def __init__(self) -> None:
        self.decisions_history: List[ReviewDecision] = []
        self.logger = logging.getLogger("ResumeAI")

    def accept_candidate(
        self,
        dossier: MasterDossier,
        entity_type: str,
        entity_id: str,
        reviewer: str,
        notes: Optional[str] = None,
        verify_with_evidence: bool = True,
    ) -> ReviewDecision:
        """Acepta un hecho candidato.
        
        Si verify_with_evidence es True, transiciona a 'verified' exigiendo validador y evidencias documentales.
        Si no cuenta con evidencias o verify_with_evidence es False, transiciona a 'declared'.
        """
        if not reviewer or not reviewer.strip():
            raise ValueError("Se requiere identificar al evaluador (reviewer) para registrar la decisión.")

        entity = self._find_entity(dossier, entity_type, entity_id)
        if entity is None:
            raise KeyError(f"No se encontró la entidad '{entity_type}' con ID '{entity_id}' en el expediente.")

        prev_status = entity.traceability.status

        # Comprobar si se puede transicionar a verified
        if verify_with_evidence:
            if not entity.traceability.evidences:
                raise ValueError(
                    f"No se puede marcar como 'verified' la entidad '{entity_id}' porque carece de evidencias documentales. "
                    "Use verify_with_evidence=False para aceptarla en estado 'declared'."
                )
            entity.traceability.verify(validated_by=reviewer.strip(), notes=notes)
        else:
            entity.traceability.declare(declared_by=reviewer.strip(), notes=notes)

        prev_hash = self._get_latest_audit_hash(dossier)
        decision = ReviewDecision(
            entity_type=entity_type,
            entity_id=entity_id,
            action=ReviewAction.ACCEPT,
            reviewer=reviewer.strip(),
            previous_status=prev_status,
            new_status=entity.traceability.status,
            notes=notes,
            previous_hash=prev_hash,
        )
        self._record_decision(dossier, decision)
        return decision

    def reject_candidate(
        self,
        dossier: MasterDossier,
        entity_type: str,
        entity_id: str,
        reviewer: str,
        notes: Optional[str] = None,
    ) -> ReviewDecision:
        """Rechaza un hecho candidato transicionándolo a 'not_demonstrated'."""
        if not reviewer or not reviewer.strip():
            raise ValueError("Se requiere identificar al evaluador (reviewer).")

        entity = self._find_entity(dossier, entity_type, entity_id)
        if entity is None:
            raise KeyError(f"No se encontró la entidad '{entity_type}' con ID '{entity_id}'.")

        prev_status = entity.traceability.status
        entity.traceability.mark_not_demonstrated(notes=notes)

        prev_hash = self._get_latest_audit_hash(dossier)
        decision = ReviewDecision(
            entity_type=entity_type,
            entity_id=entity_id,
            action=ReviewAction.REJECT,
            reviewer=reviewer.strip(),
            previous_status=prev_status,
            new_status=entity.traceability.status,
            notes=notes,
            previous_hash=prev_hash,
        )
        self._record_decision(dossier, decision)
        return decision

    def request_changes(
        self,
        dossier: MasterDossier,
        entity_type: str,
        entity_id: str,
        reviewer: str,
        notes: Optional[str] = None,
    ) -> ReviewDecision:
        """Solicita aclaraciones o soportes adicionales manteniendo el estado 'pending_confirmation'."""
        if not reviewer or not reviewer.strip():
            raise ValueError("Se requiere identificar al evaluador (reviewer).")

        entity = self._find_entity(dossier, entity_type, entity_id)
        if entity is None:
            raise KeyError(f"No se encontró la entidad '{entity_type}' con ID '{entity_id}'.")

        prev_status = entity.traceability.status
        entity.traceability.mark_pending(notes=notes)

        prev_hash = self._get_latest_audit_hash(dossier)
        decision = ReviewDecision(
            entity_type=entity_type,
            entity_id=entity_id,
            action=ReviewAction.REQUEST_CHANGES,
            reviewer=reviewer.strip(),
            previous_status=prev_status,
            new_status=entity.traceability.status,
            notes=notes,
            previous_hash=prev_hash,
        )
        self._record_decision(dossier, decision)
        return decision

    def get_history(self, entity_id: Optional[str] = None) -> List[ReviewDecision]:
        """Retorna el historial cronológico de decisiones de auditoría."""
        if entity_id:
            return [d for d in self.decisions_history if d.entity_id == entity_id]
        return list(self.decisions_history)

    def _get_latest_audit_hash(self, dossier: MasterDossier) -> Optional[str]:
        """Obtiene el hash de la última decisión registrada en los metadatos del expediente."""
        audit_log = dossier.metadata.get("review_audit_log", [])
        if audit_log and isinstance(audit_log, list):
            last_entry = audit_log[-1]
            if isinstance(last_entry, dict):
                return last_entry.get("entry_hash")
        return None

    def _record_decision(self, dossier: MasterDossier, decision: ReviewDecision) -> None:
        """Registra la decisión en la memoria del servicio y en los metadatos del expediente con enlaces inmutables."""
        self.decisions_history.append(decision)
        dossier.updated_at = datetime.now(timezone.utc)

        # Sincronizar en metadata del dossier para trazabilidad permanente en snapshots
        audit_log = dossier.metadata.setdefault("review_audit_log", [])
        audit_log.append(decision.model_dump(mode="json"))
        dossier.metadata["review_audit_head"] = decision.entry_hash
        dossier.metadata["review_audit_count"] = len(audit_log)

    @classmethod
    def verify_audit_trail(cls, dossier: MasterDossier) -> Tuple[bool, Optional[str]]:
        """Verifica la integridad criptográfica e inmutabilidad de la cadena de auditoría HITL.

        Comprueba:
        1. Que el contador 'review_audit_count' coincida con la longitud real de la lista.
        2. Que 'review_audit_head' coincida con el hash de la última decisión registrada.
        3. Que la cadena de hashes ('previous_hash' -> 'entry_hash') no presente eslabones rotos.
        4. Que el 'entry_hash' de cada registro coincida exactamente con el cálculo SHA-256 de sus campos.

        Retorna (True, None) si el registro no presenta adulteraciones.
        Retorna (False, mensaje_error) si se detecta cualquier manipulación, eliminación o discrepancia.
        """
        audit_log = dossier.metadata.get("review_audit_log", [])
        if not audit_log:
            return True, None

        expected_count = dossier.metadata.get("review_audit_count")
        if expected_count is not None and expected_count != len(audit_log):
            return False, (
                f"Discrepancia en contador de auditoría: metadatos={expected_count}, "
                f"registros_reales={len(audit_log)}"
            )

        expected_head = dossier.metadata.get("review_audit_head")
        if expected_head is not None and audit_log[-1].get("entry_hash") != expected_head:
            return False, (
                f"Discrepancia en cabecera de auditoría: head={expected_head}, "
                f"último={audit_log[-1].get('entry_hash')}"
            )

        prev_hash = None
        for idx, entry in enumerate(audit_log):
            if not isinstance(entry, dict):
                return False, f"Registro de auditoría en índice {idx} no tiene formato dict."

            if entry.get("previous_hash") != prev_hash:
                return False, (
                    f"Cadena rota en índice {idx}: previous_hash='{entry.get('previous_hash')}', "
                    f"esperado='{prev_hash}'"
                )

            entry_hash = entry.get("entry_hash")
            if not entry_hash:
                return False, f"Registro de auditoría en índice {idx} carece de entry_hash."

            computed = compute_decision_hash(
                decision_id=entry.get("decision_id", ""),
                entity_type=entry.get("entity_type", ""),
                entity_id=entry.get("entity_id", ""),
                action=entry.get("action", ""),
                reviewer=entry.get("reviewer", ""),
                timestamp_iso=entry.get("timestamp", ""),
                previous_status=entry.get("previous_status", ""),
                new_status=entry.get("new_status", ""),
                notes=entry.get("notes"),
                previous_hash=entry.get("previous_hash"),
            )
            if entry_hash != computed:
                return False, (
                    f"Hash adulterado en índice {idx} ({entry.get('decision_id')}): "
                    f"esperado='{computed}', actual='{entry_hash}'"
                )

            prev_hash = entry_hash

        return True, None

    def _find_entity(self, dossier: MasterDossier, entity_type: str, entity_id: str) -> Any:
        """Localiza una entidad dentro del expediente por su tipo e identificador."""
        e_type = entity_type.lower().strip()

        if e_type in ("identity", "professional_identity"):
            return dossier.identity

        if e_type in ("experience", "work_experience"):
            for exp in dossier.experiences:
                if exp.experience_id == entity_id:
                    return exp
                for ach in exp.achievements:
                    if ach.achievement_id == entity_id:
                        return ach

        if e_type == "education":
            for edu in dossier.education:
                if edu.education_id == entity_id:
                    return edu

        if e_type in ("certification", "certifications"):
            for cert in dossier.certifications:
                if cert.certification_id == entity_id:
                    return cert

        if e_type in ("skill", "skills"):
            for sk in dossier.skills:
                if sk.skill_id == entity_id:
                    return sk

        if e_type in ("project", "projects"):
            for prj in dossier.projects:
                if prj.project_id == entity_id:
                    return prj

        return None
