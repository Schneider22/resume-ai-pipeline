"""Pruebas unitarias para DossierQueryAdapter."""

from modules.models import (
    DocumentSource,
    Education,
    Evidence,
    MasterDossier,
    Project,
    Skill,
    VerificationState,
    WorkExperience,
)
from modules.query_adapter import DossierQueryAdapter


class TestDossierQueryAdapter:
    """Pruebas del adaptador de consultas e inspección de hechos profesionales."""

    def test_filter_by_verification_status(self):
        """Consulta hechos filtrando por verified, pending y declared."""
        dossier = MasterDossier(dossier_id="d_query_1")
        src = DocumentSource(document_id="doc_1", filename="cv.pdf", file_hash_sha256="h1")
        dossier.add_source(src)

        # Habilidad verificada
        sk1 = Skill(skill_id="sk_v", name="Python")
        sk1.traceability.add_evidence(Evidence(document_id="doc_1", excerpt="Python"))
        sk1.traceability.verify(validated_by="Auditor")
        dossier.add_skill(sk1)

        # Habilidad pendiente
        sk2 = Skill(skill_id="sk_p", name="Java")
        dossier.add_skill(sk2)

        # Experiencia declarada
        exp_d = WorkExperience(experience_id="exp_d", company="Startup", position="Dev", start_date="2020")
        exp_d.traceability.declare(declared_by="Candidato")
        dossier.add_experience(exp_d)

        query = DossierQueryAdapter(dossier)

        # Verificar consultas especializadas
        assert len(query.get_verified_skills()) == 1
        assert query.get_verified_skills()[0].name == "Python"

        assert len(query.get_verified_experiences()) == 0

        pending_facts = query.get_pending_facts()
        assert len(pending_facts["skills"]) == 1
        assert pending_facts["skills"][0].name == "Java"

        declared_facts = query.get_declared_facts()
        assert len(declared_facts["experiences"]) == 1
        assert declared_facts["experiences"][0].company == "Startup"

    def test_get_entity_provenance_resolves_document_sources(self):
        """Verifica que la consulta de procedencia resuelva la fuente física y el extracto."""
        dossier = MasterDossier(dossier_id="d_prov")
        src = DocumentSource(
            document_id="doc_diploma",
            filename="diploma_universidad.pdf",
            file_hash_sha256="abcde12345hash",
            document_type="certificate",
        )
        dossier.add_source(src)

        edu = Education(
            education_id="edu_1",
            institution="Universidad Central",
            degree="Ingeniero en Computación",
        )
        edu.traceability.add_evidence(
            Evidence(
                document_id="doc_diploma",
                excerpt="Por cuanto culminó satisfactoriamente los estudios de Ingeniería...",
                page_number=1,
            )
        )
        edu.traceability.verify(validated_by="Comité Académico", notes="Diploma cotejado")
        dossier.add_education(edu)

        query = DossierQueryAdapter(dossier)
        prov = query.get_entity_provenance("education", "edu_1")

        assert prov is not None
        assert prov["status"] == "verified"
        assert prov["validated_by"] == "Comité Académico"
        assert len(prov["evidences"]) == 1
        assert prov["evidences"][0]["source_filename"] == "diploma_universidad.pdf"
        assert prov["evidences"][0]["source_hash"] == "abcde12345hash"

    def test_verification_summary_statistics(self):
        """Verifica la generación del desglose estadístico por colección y estado."""
        dossier = MasterDossier(dossier_id="d_stats")
        dossier.add_skill(Skill(skill_id="s1", name="A"))
        dossier.add_skill(Skill(skill_id="s2", name="B"))
        dossier.add_project(Project(project_id="p1", name="P1", description="D1"))

        query = DossierQueryAdapter(dossier)
        summary = query.get_verification_summary()

        assert summary["skills"]["pending_confirmation"] == 2
        assert summary["skills"]["verified"] == 0
        assert summary["projects"]["pending_confirmation"] == 1
        assert summary["experiences"]["verified"] == 0
