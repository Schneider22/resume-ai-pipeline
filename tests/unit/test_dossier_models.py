"""Pruebas unitarias completas para los modelos del Expediente Profesional Maestro y Trazabilidad.

Cubre:
- Instanciación válida de los 11 modelos del dominio.
- Datos incompletos legítimos (campos opcionales).
- Tipos de datos inválidos y campos extra prohibidos.
- Estados de verificación válidos e inválidos.
- Transiciones de estado de trazabilidad y auditoría.
- Fechas inconsistentes y lógica de actualidad (is_current).
- Unicidad de identificadores en colecciones y entidades.
- Integridad referencial documental estricta en MasterDossier.
"""

from datetime import datetime, timezone
import pytest
from pydantic import ValidationError

from modules.models import (
    Achievement,
    Certification,
    DocumentSource,
    Education,
    Evidence,
    MasterDossier,
    ProfessionalIdentity,
    Project,
    Skill,
    TraceabilityRecord,
    VerificationState,
    WorkExperience,
)
from modules.models.dates import parse_flexible_date


# ============================================================================
# 1. VerificationState
# ============================================================================

class TestVerificationState:
    """Pruebas para el enum VerificationState."""

    def test_enum_values_exact(self):
        """Verifica que el enum contenga exactamente los 4 estados requeridos."""
        expected = {"verified", "declared", "pending_confirmation", "not_demonstrated"}
        actual = {state.value for state in VerificationState}
        assert actual == expected

    def test_invalid_state_rejected(self):
        """Verifica que un estado no contemplado en el enum sea rechazado."""
        with pytest.raises(ValidationError):
            TraceabilityRecord(status="approved")  # type: ignore


# ============================================================================
# 2. DocumentSource & Evidence
# ============================================================================

class TestDocumentSourceAndEvidence:
    """Pruebas para DocumentSource y Evidence."""

    def test_valid_document_source(self):
        """Instanciación válida de DocumentSource con metadatos opcionales."""
        doc = DocumentSource(
            document_id="doc_001",
            filename="hoja_de_vida.pdf",
            file_hash_sha256="e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
            mime_type="application/pdf",
            document_type="resume",
            page_count=3,
            metadata={"source": "upload", "uploader": "candidate"},
        )
        assert doc.document_id == "doc_001"
        assert doc.page_count == 3
        assert doc.metadata["uploader"] == "candidate"
        assert isinstance(doc.uploaded_at, datetime)

    def test_document_source_empty_ids_rejected(self):
        """Rechaza document_id o file_hash vacíos."""
        with pytest.raises(ValidationError):
            DocumentSource(
                document_id="   ",
                filename="cv.pdf",
                file_hash_sha256="abc123hash",
            )
        with pytest.raises(ValidationError):
            DocumentSource(
                document_id="doc_1",
                filename="cv.pdf",
                file_hash_sha256="",
            )

    def test_document_source_extra_fields_forbidden(self):
        """Rechaza atributos no declarados en el esquema."""
        with pytest.raises(ValidationError):
            DocumentSource(
                document_id="doc_1",
                filename="cv.pdf",
                file_hash_sha256="abc",
                extra_unknown_field="injected",  # type: ignore
            )

    def test_valid_evidence(self):
        """Instanciación válida de Evidence con datos completos."""
        ev = Evidence(
            document_id="doc_001",
            excerpt="Lideró el equipo de ingeniería de datos durante 3 años.",
            page_number=2,
            section="Experiencia Laboral",
            extraction_method="llm_extraction",
            confidence_score=0.95,
        )
        assert ev.document_id == "doc_001"
        assert ev.page_number == 2
        assert ev.confidence_score == 0.95
        assert isinstance(ev.extracted_at, datetime)

    def test_evidence_empty_fields_rejected(self):
        """Rechaza Evidence con extracto o document_id vacíos."""
        with pytest.raises(ValidationError):
            Evidence(document_id="", excerpt="Texto válido")
        with pytest.raises(ValidationError):
            Evidence(document_id="doc_1", excerpt="   ")

    def test_evidence_confidence_score_range(self):
        """Valida que confidence_score esté acotado entre 0.0 y 1.0."""
        with pytest.raises(ValidationError):
            Evidence(document_id="doc_1", excerpt="Texto", confidence_score=1.5)
        with pytest.raises(ValidationError):
            Evidence(document_id="doc_1", excerpt="Texto", confidence_score=-0.1)


# ============================================================================
# 3. TraceabilityRecord & Auditoría
# ============================================================================

class TestTraceabilityRecord:
    """Pruebas de trazabilidad, restricciones y métodos de transición."""

    def test_default_status_is_pending_confirmation(self):
        """El estado predeterminado debe ser pending_confirmation."""
        rec = TraceabilityRecord()
        assert rec.status == VerificationState.PENDING_CONFIRMATION
        assert rec.evidences == []
        assert rec.validated_by is None
        assert rec.validated_at is None

    def test_direct_verified_status_without_evidence_rejected(self):
        """No se puede crear un registro verified directamente sin evidencias."""
        with pytest.raises(ValidationError) as exc:
            TraceabilityRecord(
                status=VerificationState.VERIFIED,
                validated_by="Auditor Humano",
            )
        assert "evidencia" in str(exc.value).lower()

    def test_direct_verified_status_without_validator_rejected(self):
        """No se puede crear un registro verified directamente sin validador."""
        ev = Evidence(document_id="doc_1", excerpt="Texto de prueba")
        with pytest.raises(ValidationError) as exc:
            TraceabilityRecord(
                status=VerificationState.VERIFIED,
                evidences=[ev],
                validated_by="",
            )
        assert "validador" in str(exc.value).lower()

    def test_verify_transition_success(self):
        """Transición exitosa a verified al cumplir todos los requisitos probatorios."""
        ev = Evidence(document_id="doc_1", excerpt="Certificado oficial emitido en 2023.")
        rec = TraceabilityRecord()
        rec.add_evidence(ev)

        assert rec.status == VerificationState.PENDING_CONFIRMATION
        rec.verify(validated_by="Tech Lead Evaluator", notes="Verificado contra diploma original.")

        assert rec.status == VerificationState.VERIFIED
        assert rec.validated_by == "Tech Lead Evaluator"
        assert rec.validation_notes == "Verificado contra diploma original."
        assert isinstance(rec.validated_at, datetime)

    def test_verify_transition_without_evidence_fails(self):
        """Fallo al transicionar a verified si no hay evidencias asociadas."""
        rec = TraceabilityRecord()
        with pytest.raises(ValueError) as exc:
            rec.verify(validated_by="Auditor Humano")
        assert "evidencia" in str(exc.value).lower()

    def test_verify_transition_without_validator_fails(self):
        """Fallo al transicionar a verified sin especificar la identidad del validador."""
        ev = Evidence(document_id="doc_1", excerpt="Texto comprobable")
        rec = TraceabilityRecord(evidences=[ev])
        with pytest.raises(ValueError) as exc:
            rec.verify(validated_by="   ")
        assert "validador" in str(exc.value).lower()

    def test_declare_transition(self):
        """Transición a estado declared."""
        rec = TraceabilityRecord()
        rec.declare(declared_by="Candidato", notes="Afirmado verbalmente durante la entrevista.")
        assert rec.status == VerificationState.DECLARED
        assert rec.validated_by == "Candidato"
        assert rec.validation_notes == "Afirmado verbalmente durante la entrevista."

    def test_mark_not_demonstrated_transition(self):
        """Transición a estado not_demonstrated."""
        rec = TraceabilityRecord()
        rec.mark_not_demonstrated(notes="No se encontró mención en la documentación aportada.")
        assert rec.status == VerificationState.NOT_DEMONSTRATED
        assert rec.validation_notes == "No se encontró mención en la documentación aportada."

    def test_mark_pending_transition(self):
        """Transición a estado pending_confirmation."""
        rec = TraceabilityRecord()
        rec.declare()
        rec.mark_pending(notes="Solicitando soporte adicional.")
        assert rec.status == VerificationState.PENDING_CONFIRMATION

    def test_direct_assignment_validation(self):
        """Asignar directamente status=VERIFIED sin cumplir condiciones levanta error."""
        rec = TraceabilityRecord()
        with pytest.raises(ValidationError):
            rec.status = VerificationState.VERIFIED


# ============================================================================
# 4. Validaciones de Fecha y Períodos Laborales
# ============================================================================

class TestDateAndPeriodValidation:
    """Pruebas de coherencia temporal en WorkExperience, Education, Certification y Project."""

    def test_work_experience_valid_periods(self):
        """Formatos válidos de períodos laborales (YYYY, YYYY-MM, YYYY-MM-DD y Present)."""
        # Año solo
        exp1 = WorkExperience(
            experience_id="exp_1", company="A", position="Dev",
            start_date="2020", end_date="2021"
        )
        assert exp1.is_current is False

        # Año y mes
        exp2 = WorkExperience(
            experience_id="exp_2", company="B", position="Lead",
            start_date="2021-03", end_date="2023-08"
        )
        assert exp2.start_date == "2021-03"

        # Mismo mes de inicio y fin (válido)
        exp3 = WorkExperience(
            experience_id="exp_3", company="C", position="Consultor",
            start_date="2022-05", end_date="2022-05"
        )
        assert exp3.end_date == "2022-05"

        # Indicador de actualidad
        exp4 = WorkExperience(
            experience_id="exp_4", company="D", position="Architect",
            start_date="2023-01", end_date="Present"
        )
        assert exp4.is_current is True

    def test_work_experience_inconsistent_dates_rejected(self):
        """Rechaza cuando start_date > end_date."""
        with pytest.raises(ValidationError) as exc:
            WorkExperience(
                experience_id="exp_err", company="X", position="Dev",
                start_date="2023-05", end_date="2021-02"
            )
        assert "no puede ser posterior" in str(exc.value)

    def test_work_experience_is_current_conflict_with_past_date(self):
        """Rechaza is_current=True si end_date es explícitamente una fecha pasada."""
        with pytest.raises(ValidationError) as exc:
            WorkExperience(
                experience_id="exp_err", company="X", position="Dev",
                start_date="2018-01", end_date="2019-12", is_current=True
            )
        assert "pasado" in str(exc.value)

    def test_education_period_validation(self):
        """Valida que la educación no tenga fecha de inicio posterior a la de graduación."""
        edu_ok = Education(
            education_id="edu_1", institution="Universidad", degree="Ingeniería",
            start_date="2015", end_date="2020"
        )
        assert edu_ok.is_completed is True

        with pytest.raises(ValidationError) as exc:
            Education(
                education_id="edu_err", institution="U", degree="MSc",
                start_date="2022", end_date="2020"
            )
        assert "no puede ser posterior" in str(exc.value)

    def test_certification_dates_and_expiration(self):
        """Valida que la certificación sea consistente en vigencia."""
        cert_ok = Certification(
            certification_id="cert_1", name="GCP Cloud Architect",
            issuing_organization="Google Cloud",
            issue_date="2022-01", expiration_date="2025-01"
        )
        assert cert_ok.does_not_expire is False

        # Inconsistencia de fechas
        with pytest.raises(ValidationError) as exc:
            Certification(
                certification_id="cert_err1", name="C1", issuing_organization="Org",
                issue_date="2025-01", expiration_date="2022-01"
            )
        assert "no puede ser posterior" in str(exc.value)

        # Conflicto does_not_expire con expiration_date
        with pytest.raises(ValidationError) as exc:
            Certification(
                certification_id="cert_err2", name="C2", issuing_organization="Org",
                does_not_expire=True, expiration_date="2025-12-31"
            )
        assert "does_not_expire" in str(exc.value)

    def test_project_period_validation(self):
        """Valida coherencia en fechas de proyectos."""
        prj_ok = Project(
            project_id="prj_1", name="Pipeline", description="ETL System",
            start_date="2023-01", end_date="2023-06"
        )
        assert prj_ok.name == "Pipeline"

        with pytest.raises(ValidationError) as exc:
            Project(
                project_id="prj_err", name="P", description="Desc",
                start_date="2024-01", end_date="2023-01"
            )
        assert "no puede ser posterior" in str(exc.value)

    def test_month_names_parsing(self):
        """Prueba soporte para nombres de meses textuales en inglés y español."""
        d_may = parse_flexible_date("Mayo 2021")
        assert d_may is not None and d_may.year == 2021 and d_may.month == 5

        d_jan = parse_flexible_date("Jan 2020")
        assert d_jan is not None and d_jan.year == 2020 and d_jan.month == 1

        d_dec_end = parse_flexible_date("Dec 2022", is_end=True)
        assert d_dec_end is not None and d_dec_end.day == 31


# ============================================================================
# 5. Restricciones de Entidades y Colecciones
# ============================================================================

class TestEntityConstraints:
    """Pruebas de campos requeridos, valores negativos y unicidad en submódulos."""

    def test_required_fields_presence(self):
        """Comprueba que campos esenciales no puedan ser omitidos ni ser cadenas en blanco."""
        with pytest.raises(ValidationError):
            ProfessionalIdentity(full_name="")
        with pytest.raises(ValidationError):
            Achievement(achievement_id="a1", description="   ")
        with pytest.raises(ValidationError):
            Skill(skill_id="", name="Python")

    def test_skill_years_of_experience_non_negative(self):
        """Valida que los años de experiencia de una habilidad no sean negativos."""
        with pytest.raises(ValidationError):
            Skill(skill_id="sk_1", name="Python", years_of_experience=-1.5)

        sk = Skill(skill_id="sk_2", name="Python", years_of_experience=0.0)
        assert sk.years_of_experience == 0.0

    def test_duplicate_achievement_ids_in_work_experience_rejected(self):
        """Rechaza identificadores duplicados de logros dentro de la misma experiencia."""
        a1 = Achievement(achievement_id="ach_dup", description="Primer logro")
        a2 = Achievement(achievement_id="ach_dup", description="Segundo logro con id duplicado")
        with pytest.raises(ValidationError) as exc:
            WorkExperience(
                experience_id="exp_dup", company="Co", position="Pos",
                start_date="2020", achievements=[a1, a2]
            )
        assert "duplicados" in str(exc.value).lower()

    def test_extra_fields_forbidden_in_entities(self):
        """Garantiza extra='forbid' en todas las entidades."""
        with pytest.raises(ValidationError):
            Skill(skill_id="s1", name="SQL", hacked_field="unexpected")  # type: ignore

    def test_minimal_legitimate_incomplete_entities(self):
        """Comprueba instanciación válida con únicamente campos obligatorios."""
        ident = ProfessionalIdentity(full_name="Solo Nombre")
        assert ident.professional_headline is None
        assert ident.target_roles == []

        exp = WorkExperience(
            experience_id="exp_min", company="Empresa", position="Rol", start_date="2021"
        )
        assert exp.end_date is None
        assert exp.responsibilities == []
        assert exp.achievements == []

        edu = Education(education_id="edu_min", institution="Inst", degree="Grado")
        assert edu.start_date is None
        assert edu.field_of_study is None

        cert = Certification(
            certification_id="cert_min", name="Cert", issuing_organization="Org"
        )
        assert cert.issue_date is None
        assert cert.expiration_date is None

        sk = Skill(skill_id="sk_min", name="Git")
        assert sk.category is None
        assert sk.proficiency_level is None

        prj = Project(project_id="prj_min", name="Proj", description="Summary")
        assert prj.url is None
        assert prj.technologies == []

    def test_bad_types_raise_validation_error(self):
        """Comprueba que tipos erróneos levantan ValidationError."""
        with pytest.raises(ValidationError):
            ProfessionalIdentity(full_name=12345)  # type: ignore
        with pytest.raises(ValidationError):
            Skill(skill_id="sk_1", name="Python", years_of_experience="cinco")  # type: ignore
        with pytest.raises(ValidationError):
            WorkExperience(
                experience_id="exp_1", company="A", position="B", start_date="2020",
                responsibilities="no_es_lista"  # type: ignore
            )


# ============================================================================
# 6. MasterDossier: Integridad Referencial y Unicidad de Colecciones
# ============================================================================

class TestMasterDossier:
    """Pruebas de integridad referencial, unicidad de IDs y métodos del expediente maestro."""

    def test_valid_master_dossier_full_structure(self):
        """Instanciación completa del expediente maestro con todas las entidades vinculadas."""
        source = DocumentSource(
            document_id="doc_master_cv",
            filename="cv_juan_perez.pdf",
            file_hash_sha256="abcd1234efgh5678" * 4,
            mime_type="application/pdf",
        )
        ev = Evidence(
            document_id="doc_master_cv",
            excerpt="10 años liderando arquitecturas cloud en AWS.",
            page_number=1,
        )

        identity = ProfessionalIdentity(
            full_name="Juan Pérez",
            professional_headline="Principal Cloud Architect",
            primary_summary="Especialista en escalabilidad y alta disponibilidad.",
            email="juan.perez@example.com",
            target_roles=["Cloud Architect", "Staff Engineer"],
            core_domains=["Fintech", "SaaS B2B"],
        )
        identity.traceability.add_evidence(ev)

        ach = Achievement(
            achievement_id="ach_01",
            description="Migración de 50 microservicios a Kubernetes",
            quantifiable_result="Ahorro de $120k USD anuales",
        )
        ach.traceability.add_evidence(ev)

        exp = WorkExperience(
            experience_id="exp_01",
            company="Cloud Corp",
            position="Lead Cloud Architect",
            start_date="2020-01",
            end_date="Present",
            achievements=[ach],
            technologies_used=["AWS", "Kubernetes", "Terraform"],
        )
        exp.traceability.add_evidence(ev)

        edu = Education(
            education_id="edu_01",
            institution="Universidad Nacional",
            degree="Ingeniería de Sistemas",
            start_date="2010",
            end_date="2015",
        )
        edu.traceability.add_evidence(ev)

        cert = Certification(
            certification_id="cert_01",
            name="AWS Certified Solutions Architect - Professional",
            issuing_organization="Amazon Web Services",
            issue_date="2021-06",
            expiration_date="2024-06",
        )
        cert.traceability.add_evidence(ev)

        skill = Skill(
            skill_id="sk_01",
            name="Kubernetes",
            category="DevOps",
            proficiency_level="Expert",
            years_of_experience=6.0,
        )
        skill.traceability.add_evidence(ev)

        prj = Project(
            project_id="prj_01",
            name="Autonomous Multi-Cloud Deployer",
            description="Plataforma de despliegue automatizado",
            technologies=["Python", "Go", "Docker"],
        )
        prj.traceability.add_evidence(ev)

        dossier = MasterDossier(
            dossier_id="dossier_jp_001",
            sources=[source],
            identity=identity,
            experiences=[exp],
            education=[edu],
            certifications=[cert],
            skills=[skill],
            projects=[prj],
            metadata={"environment": "production"},
        )

        assert dossier.dossier_id == "dossier_jp_001"
        assert len(dossier.sources) == 1
        assert len(dossier.experiences) == 1
        assert len(dossier.skills) == 1
        assert dossier.identity.full_name == "Juan Pérez"

    def test_referential_integrity_violation_in_identity_rejected(self):
        """Falla si una evidencia en la identidad referencia un document_id no registrado."""
        bad_ev = Evidence(document_id="doc_ghost", excerpt="Datos no sustentados")
        ident = ProfessionalIdentity(full_name="Ana Gómez")
        ident.traceability.add_evidence(bad_ev)

        with pytest.raises(ValidationError) as exc:
            MasterDossier(sources=[], identity=ident)
        assert "integridad referencial" in str(exc.value).lower()
        assert "doc_ghost" in str(exc.value)

    def test_referential_integrity_violation_in_experience_achievement_rejected(self):
        """Falla si una evidencia en un logro anidado referencia un document_id inexistente."""
        src = DocumentSource(document_id="doc_real", filename="a.pdf", file_hash_sha256="hash1")
        bad_ev = Evidence(document_id="doc_missing", excerpt="Logro sin soporte")

        ach = Achievement(achievement_id="ach_x", description="Logro X")
        ach.traceability.add_evidence(bad_ev)

        exp = WorkExperience(
            experience_id="exp_x", company="Co", position="Dev",
            start_date="2020", achievements=[ach]
        )

        with pytest.raises(ValidationError) as exc:
            MasterDossier(sources=[src], experiences=[exp])
        assert "integridad referencial" in str(exc.value).lower()
        assert "doc_missing" in str(exc.value)

    def test_referential_integrity_violation_in_skills_rejected(self):
        """Falla si una evidencia en habilidad apunta a fuente no existente."""
        bad_ev = Evidence(document_id="fake_doc", excerpt="Experto en Python")
        sk = Skill(skill_id="sk_py", name="Python")
        sk.traceability.add_evidence(bad_ev)

        with pytest.raises(ValidationError) as exc:
            MasterDossier(sources=[], skills=[sk])
        assert "fake_doc" in str(exc.value)

    def test_referential_integrity_violation_in_education_rejected(self):
        """Falla si una evidencia en educación apunta a fuente no existente."""
        bad_ev = Evidence(document_id="edu_ghost_doc", excerpt="Diploma no respaldado")
        edu = Education(education_id="edu_1", institution="U", degree="BSc")
        edu.traceability.add_evidence(bad_ev)

        with pytest.raises(ValidationError) as exc:
            MasterDossier(sources=[], education=[edu])
        assert "edu_ghost_doc" in str(exc.value)

    def test_referential_integrity_violation_in_certification_rejected(self):
        """Falla si una evidencia en certificación apunta a fuente no existente."""
        bad_ev = Evidence(document_id="cert_ghost_doc", excerpt="Cert no respaldado")
        cert = Certification(certification_id="c_1", name="C", issuing_organization="O")
        cert.traceability.add_evidence(bad_ev)

        with pytest.raises(ValidationError) as exc:
            MasterDossier(sources=[], certifications=[cert])
        assert "cert_ghost_doc" in str(exc.value)

    def test_referential_integrity_violation_in_project_rejected(self):
        """Falla si una evidencia en proyecto apunta a fuente no existente."""
        bad_ev = Evidence(document_id="prj_ghost_doc", excerpt="Proyecto no respaldado")
        prj = Project(project_id="p_1", name="P", description="Desc")
        prj.traceability.add_evidence(bad_ev)

        with pytest.raises(ValidationError) as exc:
            MasterDossier(sources=[], projects=[prj])
        assert "prj_ghost_doc" in str(exc.value)

    def test_duplicate_document_ids_rejected(self):
        """Rechaza fuentes documentales con document_id repetido."""
        s1 = DocumentSource(document_id="doc_same", filename="a.pdf", file_hash_sha256="h1")
        s2 = DocumentSource(document_id="doc_same", filename="b.pdf", file_hash_sha256="h2")

        with pytest.raises(ValidationError) as exc:
            MasterDossier(sources=[s1, s2])
        assert "duplicado en sources" in str(exc.value).lower()

    def test_duplicate_experience_ids_rejected(self):
        """Rechaza experiencias con experience_id repetido."""
        e1 = WorkExperience(experience_id="exp_dup", company="A", position="Dev", start_date="2020")
        e2 = WorkExperience(experience_id="exp_dup", company="B", position="Lead", start_date="2021")

        with pytest.raises(ValidationError) as exc:
            MasterDossier(experiences=[e1, e2])
        assert "duplicado en experiences" in str(exc.value).lower()

    def test_duplicate_education_ids_rejected(self):
        """Rechaza educación con education_id repetido."""
        e1 = Education(education_id="edu_dup", institution="U1", degree="D1")
        e2 = Education(education_id="edu_dup", institution="U2", degree="D2")

        with pytest.raises(ValidationError) as exc:
            MasterDossier(education=[e1, e2])
        assert "duplicado en education" in str(exc.value).lower()

    def test_duplicate_certification_ids_rejected(self):
        """Rechaza certificaciones con certification_id repetido."""
        c1 = Certification(certification_id="c_dup", name="C1", issuing_organization="O1")
        c2 = Certification(certification_id="c_dup", name="C2", issuing_organization="O2")

        with pytest.raises(ValidationError) as exc:
            MasterDossier(certifications=[c1, c2])
        assert "duplicado en certifications" in str(exc.value).lower()

    def test_duplicate_skill_ids_rejected(self):
        """Rechaza habilidades con skill_id repetido."""
        sk1 = Skill(skill_id="sk_same", name="Python")
        sk2 = Skill(skill_id="sk_same", name="Java")

        with pytest.raises(ValidationError) as exc:
            MasterDossier(skills=[sk1, sk2])
        assert "duplicado en skills" in str(exc.value).lower()

    def test_duplicate_project_ids_rejected(self):
        """Rechaza proyectos con project_id repetido."""
        p1 = Project(project_id="prj_dup", name="P1", description="D1")
        p2 = Project(project_id="prj_dup", name="P2", description="D2")

        with pytest.raises(ValidationError) as exc:
            MasterDossier(projects=[p1, p2])
        assert "duplicado en projects" in str(exc.value).lower()

    def test_dossier_helper_methods(self):
        """Verifica los métodos dinámicos de adición, consulta y filtrado por estado."""
        dossier = MasterDossier()
        src = DocumentSource(document_id="doc_10", filename="cert.pdf", file_hash_sha256="h10")
        dossier.add_source(src)

        assert dossier.get_source("doc_10") == src
        assert dossier.get_source("nonexistent") is None

        # Reintento de agregar fuente duplicada
        with pytest.raises(ValueError) as exc:
            dossier.add_source(src)
        assert "ya existe una fuente" in str(exc.value).lower()

        # Agregar habilidad verificada
        ev = Evidence(document_id="doc_10", excerpt="Certificado de AWS")
        sk_verified = Skill(skill_id="sk_aws", name="AWS")
        sk_verified.traceability.add_evidence(ev)
        sk_verified.traceability.verify(validated_by="Certifier")
        dossier.add_skill(sk_verified)

        # Agregar habilidad pendiente
        sk_pending = Skill(skill_id="sk_rust", name="Rust")
        dossier.add_skill(sk_pending)

        assert len(dossier.skills) == 2
        verified_skills = dossier.get_verified_skills()
        assert len(verified_skills) == 1
        assert verified_skills[0].skill_id == "sk_aws"

        # Reintento de agregar habilidad duplicada
        with pytest.raises(ValueError):
            dossier.add_skill(sk_verified)

        # Reintento de agregar habilidad con documento inexistente
        bad_sk = Skill(skill_id="sk_bad", name="Bad")
        bad_sk.traceability.add_evidence(Evidence(document_id="doc_999", excerpt="No doc"))
        with pytest.raises(ValueError) as exc:
            dossier.add_skill(bad_sk)
        assert "integridad referencial" in str(exc.value).lower()

        # Adición dinámica de experiencia con verificación
        exp = WorkExperience(
            experience_id="exp_dynamic", company="Acme", position="Architect", start_date="2022"
        )
        exp.traceability.add_evidence(ev)
        exp.traceability.verify(validated_by="HR Reviewer")
        dossier.add_experience(exp)
        assert len(dossier.get_verified_experiences()) == 1

        # Adición dinámica de educación, certificación y proyecto
        edu = Education(education_id="edu_dyn", institution="Uni", degree="Eng")
        dossier.add_education(edu)
        assert len(dossier.education) == 1

        cert = Certification(certification_id="cert_dyn", name="Cert", issuing_organization="Org")
        dossier.add_certification(cert)
        assert len(dossier.certifications) == 1

        prj = Project(project_id="prj_dyn", name="Proj", description="D")
        dossier.add_project(prj)
        assert len(dossier.projects) == 1

        ident = ProfessionalIdentity(full_name="Carlos Ruiz")
        dossier.set_identity(ident)
        assert dossier.identity.full_name == "Carlos Ruiz"
