"""Pruebas unitarias para MasterDossierRepository.

Cubre:
- Creación y recuperación del expediente maestro.
- Persistencia y serialización Pydantic.
- Generación de snapshots históricos inmutables.
- Versionamiento semántico (major, minor, patch, auto).
- Escritura atómica libre de corrupción parcial.
- Integridad de hashes criptográficos SHA-256.
- Manejo defensivo ante JSON corrupto sin destruir archivos.
- Idempotencia de operaciones sin cambios reales.
"""

import hashlib
import json
from pathlib import Path
import pytest

from modules.dossier_repository import (
    DossierCorruptedError,
    DossierNotFoundError,
    MasterDossierRepository,
    SnapshotError,
    bump_version,
    determine_bump_level,
)
from modules.models import (
    DocumentSource,
    Evidence,
    MasterDossier,
    ProfessionalIdentity,
    Skill,
    WorkExperience,
)


class TestRepositoryCreationAndRetrieval:
    """Pruebas de inicialización, creación y carga básica."""

    def test_create_new_dossier(self, tmp_path: Path):
        """Crea un nuevo expediente maestro en el repositorio y verifica su persistencia."""
        repo = MasterDossierRepository(data_dir=tmp_path)
        ident = ProfessionalIdentity(full_name="Elena Rivas", professional_headline="ML Lead")
        dossier = repo.create_dossier(dossier_id="dossier_elena", identity=ident)

        assert repo.exists()
        assert dossier.dossier_id == "dossier_elena"
        assert dossier.version == "1.0.0"
        assert dossier.identity is not None
        assert dossier.identity.full_name == "Elena Rivas"

        # Verificar en disco
        loaded = repo.load()
        assert loaded.dossier_id == "dossier_elena"
        assert loaded.identity is not None
        assert loaded.identity.professional_headline == "ML Lead"

    def test_load_nonexistent_dossier_raises_not_found(self, tmp_path: Path):
        """Cargar cuando el archivo no existe levanta DossierNotFoundError."""
        repo = MasterDossierRepository(data_dir=tmp_path)
        with pytest.raises(DossierNotFoundError) as exc:
            repo.load()
        assert "no se encontró" in str(exc.value).lower()

    def test_repository_configurable_paths(self, tmp_path: Path):
        """Verifica que los subdirectorios y rutas sean plenamente configurables."""
        custom_data = tmp_path / "custom_data"
        repo = MasterDossierRepository(
            data_dir=custom_data,
            dossier_filename="custom_dossier.json",
            documents_dirname="custom_docs",
            history_dirname="custom_history",
        )
        repo.initialize_storage()

        assert repo.dossier_path == custom_data / "custom_dossier.json"
        assert repo.documents_dir == custom_data / "custom_docs"
        assert repo.history_dir == custom_data / "custom_history"
        assert repo.documents_dir.is_dir()
        assert repo.history_dir.is_dir()


class TestRepositoryPersistenceAndSerialization:
    """Pruebas de serialización e integridad de hashes."""

    def test_save_and_reload_full_structure(self, tmp_path: Path):
        """Serializa y recarga una estructura con fuentes, experiencias y habilidades."""
        repo = MasterDossierRepository(data_dir=tmp_path)
        dossier = repo.create_dossier(dossier_id="dossier_full")

        src = DocumentSource(document_id="doc_01", filename="cv.pdf", file_hash_sha256="h01")
        dossier.add_source(src)

        ev = Evidence(document_id="doc_01", excerpt="Lideró desarrollo Python")
        sk = Skill(skill_id="sk_py", name="Python", years_of_experience=4.0)
        sk.traceability.add_evidence(ev)
        dossier.add_skill(sk)

        exp = WorkExperience(
            experience_id="exp_01", company="Acme", position="Dev", start_date="2021"
        )
        exp.traceability.add_evidence(ev)
        dossier.add_experience(exp)

        saved, modified = repo.save(dossier)
        assert modified is True

        reloaded = repo.load()
        assert len(reloaded.sources) == 1
        assert len(reloaded.skills) == 1
        assert len(reloaded.experiences) == 1
        assert reloaded.skills[0].traceability.evidences[0].document_id == "doc_01"

    def test_hash_integrity(self, tmp_path: Path):
        """Verifica que get_content_hash() corresponda exactamente al SHA-256 del archivo."""
        repo = MasterDossierRepository(data_dir=tmp_path)
        dossier = repo.create_dossier(dossier_id="dossier_hash")

        hash_before = repo.get_content_hash()
        assert hash_before is not None

        # Comprobar cálculo manual
        disk_bytes = repo.dossier_path.read_bytes().replace(b"\r\n", b"\n")
        expected_hash = hashlib.sha256(disk_bytes).hexdigest()
        assert hash_before == expected_hash

        # Modificar archivo y verificar cambio de hash
        dossier.metadata["updated"] = True
        repo.save(dossier)
        hash_after = repo.get_content_hash()
        assert hash_after != hash_before


class TestRepositorySnapshotsAndVersioning:
    """Pruebas de snapshots históricos y versionamiento semántico."""

    def test_snapshots_created_before_modification(self, tmp_path: Path):
        """Comprueba que se genera un snapshot de la versión previa antes de guardar cambios."""
        repo = MasterDossierRepository(data_dir=tmp_path)
        dossier = repo.create_dossier(dossier_id="dossier_snap")
        assert len(repo.list_snapshots()) == 0

        # Agregar entidad (debe disparar snapshot de v1.0.0 y bump a v1.1.0)
        src = DocumentSource(document_id="doc_1", filename="a.pdf", file_hash_sha256="h1")
        dossier.add_source(src)
        saved, modified = repo.save(dossier, notes="Agregada fuente documental")

        assert modified is True
        assert saved.version == "1.1.0"

        # Verificar snapshot
        snaps = repo.list_snapshots()
        assert len(snaps) == 1
        assert snaps[0]["previous_version"] == "1.0.0"
        assert snaps[0]["notes"] == "Agregada fuente documental"

        # Cargar snapshot y constatar que es la versión 1.0.0 previa
        snap_dossier = repo.load_snapshot(snaps[0]["filename"])
        assert snap_dossier.version == "1.0.0"
        assert len(snap_dossier.sources) == 0

    def test_semantic_versioning_levels(self, tmp_path: Path):
        """Valida las reglas de incremento: MINOR para entidades, PATCH para ediciones, MAJOR para incompatibilidad."""
        repo = MasterDossierRepository(data_dir=tmp_path)
        dossier = repo.create_dossier(dossier_id="dossier_semver")

        # 1. MINOR: nueva entidad
        sk = Skill(skill_id="sk_1", name="Go")
        dossier.add_skill(sk)
        saved_minor, _ = repo.save(dossier)
        assert saved_minor.version == "1.1.0"

        # 2. PATCH: modificación de metadatos o atributos sin nuevas entidades
        saved_minor.metadata["author"] = "CI"
        saved_patch, _ = repo.save(saved_minor)
        assert saved_patch.version == "1.1.1"

        # 3. MAJOR: incremento explícito mayor
        saved_major, _ = repo.save(saved_patch, bump="major")
        assert saved_major.version == "2.0.0"

    def test_save_with_bump_none_preserves_version(self, tmp_path: Path):
        """Si bump es None, conserva la versión asignada en el modelo sin alterar semver."""
        repo = MasterDossierRepository(data_dir=tmp_path)
        dossier = repo.create_dossier(dossier_id="dossier_nobump")
        dossier.metadata["updated"] = True
        saved, _ = repo.save(dossier, bump=None)
        assert saved.version == "1.0.0"

    def test_load_snapshot_nonexistent_and_corrupt(self, tmp_path: Path):
        """Cargar un snapshot inexistente o corrupto levanta SnapshotError."""
        repo = MasterDossierRepository(data_dir=tmp_path)
        repo.initialize_storage()

        with pytest.raises(SnapshotError) as exc:
            repo.load_snapshot("nonexistent_snap.json")
        assert "no encontrado" in str(exc.value).lower()

        # Snapshot corrupto
        corrupt_snap = repo.history_dir / "snap_bad.json"
        corrupt_snap.write_text("{ corrupt", encoding="utf-8")
        with pytest.raises(SnapshotError) as exc2:
            repo.load_snapshot("snap_bad.json")
        assert "no se pudo cargar el snapshot" in str(exc2.value).lower()

    def test_determine_bump_level_function_directly(self):
        """Valida la función pura determine_bump_level con distintas combinaciones de entidades."""
        d1 = MasterDossier(dossier_id="d1")
        d2 = MasterDossier(dossier_id="d1")

        # Sin cambios -> patch
        assert determine_bump_level(d1, d2) == "patch"

        # Nueva habilidad -> minor
        d2.add_skill(Skill(skill_id="sk1", name="Python"))
        assert determine_bump_level(d1, d2) == "minor"

        # Eliminación de entidad preexistente -> major
        assert determine_bump_level(d2, d1) == "major"

    def test_bump_version_utility(self):
        """Prueba unitaria de la función pura bump_version."""
        assert bump_version("1.0.0", "patch") == "1.0.1"
        assert bump_version("1.0.0", "minor") == "1.1.0"
        assert bump_version("1.0.0", "major") == "2.0.0"
        assert bump_version("2.4.9", "patch") == "2.4.10"
        assert bump_version("2.4.9", "minor") == "2.5.0"

        with pytest.raises(ValueError):
            bump_version("1.0.0", "invalid_level")


class TestRepositoryIdempotenceAndAtomicWrite:
    """Pruebas de idempotencia y robustez de escritura."""

    def test_idempotent_save_no_modifications(self, tmp_path: Path):
        """Guardar un expediente idéntico no realiza cambios, no genera snapshots ni sube versión."""
        repo = MasterDossierRepository(data_dir=tmp_path)
        dossier = repo.create_dossier(dossier_id="dossier_idem")

        # Primer re-intento idéntico
        saved, modified = repo.save(dossier)
        assert modified is False
        assert saved.version == "1.0.0"
        assert len(repo.list_snapshots()) == 0

        # Segundo re-intento idéntico
        saved2, modified2 = repo.save(dossier)
        assert modified2 is False
        assert len(repo.list_snapshots()) == 0

    def test_atomic_write_replaces_cleanly(self, tmp_path: Path):
        """Verifica que la escritura atómica no deje archivos temporales huérfanos."""
        repo = MasterDossierRepository(data_dir=tmp_path)
        dossier = repo.create_dossier(dossier_id="dossier_atomic")

        # Verificar que no hay archivos .tmp
        tmp_files = list(tmp_path.glob("*.tmp*"))
        assert len(tmp_files) == 0


class TestRepositoryCorruptionHandling:
    """Pruebas de protección ante archivos corruptos o no conformes."""

    def test_corrupt_json_raises_dossier_corrupted_error(self, tmp_path: Path):
        """Si el JSON está malformado, lanza DossierCorruptedError sin destruir el archivo."""
        repo = MasterDossierRepository(data_dir=tmp_path)
        repo.initialize_storage()

        # Escribir contenido corrupto
        corrupt_content = "{ this is clearly not valid json: 123"
        repo.dossier_path.write_text(corrupt_content, encoding="utf-8")

        with pytest.raises(DossierCorruptedError) as exc:
            repo.load()
        assert "corrupto o malformado" in str(exc.value).lower()

        # El archivo corrupto DEBE preservarse intacto
        assert repo.dossier_path.read_text(encoding="utf-8") == corrupt_content

    def test_schema_violation_raises_dossier_corrupted_error(self, tmp_path: Path):
        """Si el JSON es válido sintácticamente pero viola el esquema Pydantic, levanta error."""
        repo = MasterDossierRepository(data_dir=tmp_path)
        repo.initialize_storage()

        # JSON válido pero faltan campos o tiene tipos incompatibles
        invalid_schema = json.dumps({"dossier_id": "", "version": 12345})
        repo.dossier_path.write_text(invalid_schema, encoding="utf-8")

        with pytest.raises(DossierCorruptedError) as exc:
            repo.load()
        assert "no cumple con el esquema" in str(exc.value).lower()

        # Archivo preservado
        assert repo.dossier_path.read_text(encoding="utf-8") == invalid_schema

    def test_save_refuses_to_overwrite_corrupt_active_file(self, tmp_path: Path):
        """save() se rehúsa a sobrescribir un archivo activo corrupto para evitar pérdida de datos."""
        repo = MasterDossierRepository(data_dir=tmp_path)
        repo.initialize_storage()
        repo.dossier_path.write_text("{ corrupt json", encoding="utf-8")

        new_dossier = MasterDossier(dossier_id="clean_dossier")
        with pytest.raises(DossierCorruptedError) as exc:
            repo.save(new_dossier)
        assert "archivo actual está corrupto" in str(exc.value).lower()
