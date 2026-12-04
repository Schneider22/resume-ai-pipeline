"""Repositorio para la persistencia, versionamiento semántico y snapshots del Expediente Profesional Maestro."""

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Tuple, Union
import uuid

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from modules.models.dossier import MasterDossier
from modules.models.entities import ProfessionalIdentity


# ============================================================================
# Excepciones del Dominio del Repositorio
# ============================================================================

class DossierRepositoryError(Exception):
    """Excepción base para errores en el repositorio del expediente."""
    pass


class DossierNotFoundError(DossierRepositoryError, FileNotFoundError):
    """El archivo del expediente maestro no existe en la ruta configurada."""
    pass


class DossierCorruptedError(DossierRepositoryError, ValueError):
    """El archivo del expediente contiene JSON corrupto o viola el esquema de dominio."""
    pass


class SnapshotError(DossierRepositoryError):
    """Error al generar o recuperar snapshots históricos del expediente."""
    pass


# ============================================================================
# Modelo de Metadatos del Snapshot
# ============================================================================

class SnapshotMetadata(BaseModel):
    """Metadatos descriptivos de un snapshot histórico inmutable."""

    model_config = ConfigDict(validate_assignment=True, extra="forbid")

    snapshot_id: str = Field(description="Identificador único del snapshot")
    previous_version: str = Field(description="Versión semántica del expediente en este snapshot")
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        description="Fecha y hora de captura del snapshot",
    )
    content_hash_sha256: str = Field(description="Hash criptográfico SHA-256 del contenido congelado")
    filename: str = Field(description="Nombre de archivo del snapshot en el directorio history")
    notes: Optional[str] = Field(default=None, description="Motivo o contexto del guardado")


# ============================================================================
# Utilidades de Versionamiento Semántico
# ============================================================================

def bump_version(current_version: str, level: str) -> str:
    """Incrementa la versión semántica según el nivel indicado (major, minor, patch)."""
    m = re.match(r"^(\d+)\.(\d+)\.(\d+)$", current_version.strip())
    if not m:
        major, minor, patch = 1, 0, 0
    else:
        major, minor, patch = int(m.group(1)), int(m.group(2)), int(m.group(3))

    lvl = level.lower().strip()
    if lvl == "major":
        return f"{major + 1}.0.0"
    elif lvl == "minor":
        return f"{major}.{minor + 1}.0"
    elif lvl == "patch":
        return f"{major}.{minor}.{patch + 1}"
    else:
        raise ValueError(f"Nivel de versionamiento no reconocido: '{level}'. Use 'major', 'minor' o 'patch'.")


def determine_bump_level(old_dossier: MasterDossier, new_dossier: MasterDossier) -> str:
    """Analiza automáticamente las diferencias entre versiones para determinar el incremento semántico.
    
    Reglas:
    - MAJOR: Incompatibilidad estructural o reducción masiva de entidades clave.
    - MINOR: Incorporación de nuevas fuentes documentales o nuevas entidades (experiencias, habilidades, etc.).
    - PATCH: Modificaciones, correcciones menores de atributos, estados de verificación o metadatos.
    """
    old_docs = {s.document_id for s in old_dossier.sources}
    new_docs = {s.document_id for s in new_dossier.sources}
    old_exps = {e.experience_id for e in old_dossier.experiences}
    new_exps = {e.experience_id for e in new_dossier.experiences}
    old_edus = {e.education_id for e in old_dossier.education}
    new_edus = {e.education_id for e in new_dossier.education}
    old_certs = {c.certification_id for c in old_dossier.certifications}
    new_certs = {c.certification_id for c in new_dossier.certifications}
    old_skills = {s.skill_id for s in old_dossier.skills}
    new_skills = {s.skill_id for s in new_dossier.skills}
    old_prjs = {p.project_id for p in old_dossier.projects}
    new_prjs = {p.project_id for p in new_dossier.projects}

    # Si se agregaron nuevas entidades o fuentes documentales -> MINOR
    has_new_entities = bool(
        (new_docs - old_docs)
        or (new_exps - old_exps)
        or (new_edus - old_edus)
        or (new_certs - old_certs)
        or (new_skills - old_skills)
        or (new_prjs - old_prjs)
    )
    if has_new_entities:
        return "minor"

    # Si se eliminaron entidades preexistentes, podría considerarse un cambio de mayor impacto
    has_removed_entities = bool(
        (old_docs - new_docs)
        or (old_exps - new_exps)
        or (old_edus - new_edus)
        or (old_certs - new_certs)
        or (old_skills - new_skills)
        or (old_prjs - new_prjs)
    )
    if has_removed_entities:
        return "major"

    # En cualquier otro caso (edición de campos, cambio de estado de verificación, notas) -> PATCH
    return "patch"


# ============================================================================
# MasterDossierRepository
# ============================================================================

class MasterDossierRepository:
    """Repositorio responsable de la persistencia atómica, versionamiento y snapshots del MasterDossier."""

    def __init__(
        self,
        data_dir: Optional[Union[str, Path]] = None,
        dossier_filename: str = "master_dossier.json",
        documents_dirname: str = "documents",
        history_dirname: str = "history",
    ) -> None:
        self.data_dir = Path(data_dir) if data_dir is not None else Path("data")
        self.dossier_path = self.data_dir / dossier_filename
        self.documents_dir = self.data_dir / documents_dirname
        self.history_dir = self.data_dir / history_dirname

    def initialize_storage(self) -> None:
        """Crea la estructura de carpetas necesaria (data/, documents/, history/) si no existen."""
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.documents_dir.mkdir(parents=True, exist_ok=True)
        self.history_dir.mkdir(parents=True, exist_ok=True)

    def exists(self) -> bool:
        """Indica si el archivo principal del expediente existe en disco."""
        return self.dossier_path.is_file()

    def get_content_hash(self) -> Optional[str]:
        """Calcula el hash criptográfico SHA-256 del archivo activo en disco, o None si no existe."""
        if not self.exists():
            return None
        content_bytes = self.dossier_path.read_bytes().replace(b"\r\n", b"\n")
        return hashlib.sha256(content_bytes).hexdigest()

    def create_dossier(
        self,
        dossier_id: Optional[str] = None,
        identity: Optional[ProfessionalIdentity] = None,
        save: bool = True,
    ) -> MasterDossier:
        """Crea e inicializa una nueva instancia canónica del expediente maestro."""
        kwargs: Dict[str, Any] = {"version": "1.0.0"}
        if dossier_id:
            kwargs["dossier_id"] = dossier_id
        if identity:
            kwargs["identity"] = identity

        dossier = MasterDossier(**kwargs)
        if save:
            self.save(dossier, bump=None, notes="Inicialización de nuevo expediente maestro")
        return dossier

    def load(self) -> MasterDossier:
        """Carga y valida el expediente maestro activo desde disco.
        
        Garantiza que errores de sintaxis JSON o violaciones de validación Pydantic
        sean reportados descriptivamente sin destruir ni modificar el archivo preexistente.
        """
        if not self.exists():
            raise DossierNotFoundError(
                f"No se encontró el archivo del expediente maestro en: '{self.dossier_path.resolve()}'"
            )

        try:
            raw_content = self.dossier_path.read_text(encoding="utf-8")
        except Exception as e:
            raise DossierCorruptedError(f"Error de lectura en '{self.dossier_path}': {e}") from e

        try:
            data = json.loads(raw_content)
        except json.JSONDecodeError as jde:
            raise DossierCorruptedError(
                f"Archivo JSON corrupto o malformado en '{self.dossier_path}': {jde}"
            ) from jde

        try:
            return MasterDossier.model_validate(data)
        except ValidationError as ve:
            raise DossierCorruptedError(
                f"El archivo en '{self.dossier_path}' no cumple con el esquema MasterDossier: {ve}"
            ) from ve

    def save(
        self,
        dossier: MasterDossier,
        bump: Optional[str] = "auto",
        notes: Optional[str] = None,
    ) -> Tuple[MasterDossier, bool]:
        """Guarda modificaciones en el expediente maestro de manera atómica e idempotente.
        
        Si el contenido nuevo es idéntico al actual en disco, la operación es idempotente
        (no genera snapshot, no incrementa versión, retorna False como indicador de modificación).
        
        Si hay cambios reales:
        1. Genera un snapshot histórico previo en history/ con su versión, hash y fecha.
        2. Aplica el incremento de versión semántica (major, minor, patch o auto).
        3. Realiza la escritura atómica reemplazando el archivo activo sin riesgo de corrupción parcial.
        
        Retorna:
            (dossier_guardado, fue_modificado)
        """
        self.initialize_storage()

        # Si el expediente no existe previamente, es el guardado inicial
        if not self.exists():
            json_str = dossier.model_dump_json(indent=2)
            _atomic_write(self.dossier_path, json_str)
            return dossier, True

        # Expediente preexistente: comprobar idempotencia mediante SHA-256 normalizado
        old_raw_bytes = self.dossier_path.read_bytes().replace(b"\r\n", b"\n")
        old_hash = hashlib.sha256(old_raw_bytes).hexdigest()

        # Serialización preliminar para comparar hash
        candidate_json_str = dossier.model_dump_json(indent=2)
        candidate_bytes = candidate_json_str.encode("utf-8")
        candidate_hash = hashlib.sha256(candidate_bytes).hexdigest()

        if old_hash == candidate_hash and bump not in ("major", "minor", "patch"):
            # Idempotencia: el contenido es idéntico y no se solicitó un incremento de versión explícito
            return dossier, False

        # Intentar cargar el expediente previo para comparar entidades y generar snapshot
        try:
            old_dossier = MasterDossier.model_validate_json(old_raw_bytes.decode("utf-8"))
        except Exception:
            # Si el archivo previo está corrupto en disco, no sobreescribir ciegamente
            raise DossierCorruptedError(
                f"No se puede guardar sobre '{self.dossier_path}' porque el archivo actual está corrupto. "
                "Respalde o repare el archivo antes de modificarlo para evitar pérdida de datos."
            )

        # 1. Generar Snapshot histórico antes de modificar
        self._create_snapshot(
            old_dossier=old_dossier,
            old_raw_bytes=old_raw_bytes,
            old_hash=old_hash,
            notes=notes,
        )

        # 2. Gestionar versionamiento semántico
        if bump == "auto":
            level = determine_bump_level(old_dossier, dossier)
            dossier.version = bump_version(old_dossier.version, level)
        elif bump in ("major", "minor", "patch"):
            dossier.version = bump_version(old_dossier.version, bump)
        # Si bump es None o no reconocido, se conserva la versión provista en dossier

        dossier.updated_at = datetime.now(timezone.utc)

        # 3. Escritura atómica final
        final_json_str = dossier.model_dump_json(indent=2)
        _atomic_write(self.dossier_path, final_json_str)

        return dossier, True

    def list_snapshots(self) -> List[Dict[str, Any]]:
        """Lista todos los snapshots históricos disponibles en history/ ordenados por fecha."""
        if not self.history_dir.exists():
            return []

        snapshots = []
        for file in sorted(self.history_dir.glob("*.json")):
            try:
                data = json.loads(file.read_text(encoding="utf-8"))
                meta = data.get("snapshot_metadata", {})
                snapshots.append({
                    "snapshot_id": meta.get("snapshot_id", file.stem),
                    "previous_version": meta.get("previous_version", "unknown"),
                    "created_at": meta.get("created_at"),
                    "content_hash_sha256": meta.get("content_hash_sha256"),
                    "filename": file.name,
                    "filepath": str(file),
                    "notes": meta.get("notes"),
                })
            except Exception:
                continue

        return snapshots

    def load_snapshot(self, snapshot_identifier: Union[str, Path]) -> MasterDossier:
        """Carga y valida un expediente almacenado en un snapshot histórico."""
        path = Path(snapshot_identifier)
        if not path.is_file():
            # Buscar por nombre dentro de history_dir
            candidate = self.history_dir / str(snapshot_identifier)
            if not candidate.is_file() and not candidate.name.endswith(".json"):
                candidate = self.history_dir / f"{snapshot_identifier}.json"
            if not candidate.is_file():
                raise SnapshotError(f"Snapshot no encontrado: '{snapshot_identifier}'")
            path = candidate

        try:
            content = path.read_text(encoding="utf-8")
            data = json.loads(content)
            # Los snapshots almacenan {"snapshot_metadata": ..., "dossier": ...}
            if "dossier" in data and isinstance(data["dossier"], dict):
                return MasterDossier.model_validate(data["dossier"])
            # Fallback en caso de almacenar el documento plano
            return MasterDossier.model_validate(data)
        except Exception as e:
            raise SnapshotError(f"No se pudo cargar el snapshot desde '{path}': {e}") from e

    def _create_snapshot(
        self,
        old_dossier: MasterDossier,
        old_raw_bytes: bytes,
        old_hash: str,
        notes: Optional[str] = None,
    ) -> Path:
        """Crea un snapshot inmutable garantizando no sobrescribir registros previos."""
        self.history_dir.mkdir(parents=True, exist_ok=True)

        timestamp_str = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
        short_hash = old_hash[:8]
        snapshot_id = f"snap_v{old_dossier.version}_{timestamp_str}_{short_hash}"
        filename = f"master_dossier_v{old_dossier.version}_{timestamp_str}_{short_hash}.json"
        snapshot_path = self.history_dir / filename

        if snapshot_path.exists():
            raise SnapshotError(
                f"Conflicto de snapshot: ya existe un archivo con el nombre '{filename}'"
            )

        metadata = SnapshotMetadata(
            snapshot_id=snapshot_id,
            previous_version=old_dossier.version,
            content_hash_sha256=old_hash,
            filename=filename,
            notes=notes,
        )

        old_data = json.loads(old_raw_bytes.decode("utf-8"))
        snapshot_payload = {
            "snapshot_metadata": metadata.model_dump(mode="json"),
            "dossier": old_data,
        }

        snapshot_json = json.dumps(snapshot_payload, indent=2, ensure_ascii=False)
        _atomic_write(snapshot_path, snapshot_json)
        return snapshot_path


# ============================================================================
# Escritura Atómica en Sistema de Archivos
# ============================================================================

def _atomic_write(file_path: Path, content: str) -> None:
    """Escribe contenido a un archivo de manera atómica mediante renombrado seguro."""
    file_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = file_path.with_suffix(f".tmp.{uuid.uuid4().hex[:8]}")
    try:
        with open(temp_path, "w", encoding="utf-8", newline="\n") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp_path, file_path)
    except Exception:
        if temp_path.exists():
            try:
                temp_path.unlink()
            except OSError:
                pass
        raise
