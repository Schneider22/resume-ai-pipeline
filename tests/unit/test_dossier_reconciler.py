"""Pruebas unitarias para DossierReconciler.

Cubre:
- Detección de duplicados exactos (habilidades, experiencias, certificaciones, educación, proyectos).
- Detección de duplicados semánticos y alias tecnológicos (k8s vs Kubernetes, ReactJS vs React).
- Detección de duplicados inter-entidades (Certificaciones vs Habilidades).
- Identificación de conflictos cronológicos (solapamientos prolongados entre empleos distintos).
- Identificación de discrepancias entre fuentes documentales (fechas discordantes para el mismo cargo).
- Propuestas de fusión de evidencias sin pérdida documental.
- Regla fundamental no destructiva: la reconciliación NO modifica el expediente bajo ninguna circunstancia.
- Preservación de estados de verificación en las propuestas.
"""

from pathlib import Path
import pytest

from modules.models import (
    Certification,
    DocumentSource,
    Education,
    Evidence,
    MasterDossier,
    Project,
    ReconciliationIssueType,
    Skill,
    VerificationState,
    WorkExperience,
)
from modules.reconciler import (
    DossierReconciler,
    normalize_company_name,
    normalize_job_title,
    normalize_skill_name,
)


class TestReconcilerNormalization:
    """Pruebas de normalización determinística de texto sin dependencias externas."""

    def test_normalize_skill_name_aliases(self):
        """Resuelve alias tecnológicos conocidos a su forma canónica."""
        assert normalize_skill_name("k8s") == "kubernetes"
        assert normalize_skill_name("Kubernetes") == "kubernetes"
        assert normalize_skill_name("ReactJS") == "react"
        assert normalize_skill_name("react.js") == "react"
        assert normalize_skill_name("Postgres") == "postgresql"
        assert normalize_skill_name("Node.js") == "node.js"
        assert normalize_skill_name("TS") == "typescript"
        assert normalize_skill_name("Python") == "python"

    def test_normalize_company_name_suffixes(self):
        """Elimina sufijos corporativos legales y puntuación superflua."""
        assert normalize_company_name("Google LLC") == "google"
        assert normalize_company_name("Google, Inc.") == "google"
        assert normalize_company_name("Amazon Web Services Inc") == "amazon web services"
        assert normalize_company_name("MercadoLibre S.A.") == "mercadolibre"

    def test_normalize_job_title_abbreviations(self):
        """Expande abreviaturas de títulos a sus formas completas."""
        assert normalize_job_title("Sr. Dev") == "senior developer"
        assert normalize_job_title("Senior Developer") == "senior developer"
        assert normalize_job_title("Lead Eng") == "lead engineer"


class TestReconcilerDuplicatesAndSemantics:
    """Pruebas de detección de duplicados exactos y semánticos."""

    def test_exact_duplicate_skills_same_source(self):
        """Detecta duplicado exacto de habilidad cuando comparten la misma fuente o no tienen fuentes distintas."""
        dossier = MasterDossier(dossier_id="d_sk_dup")
        sk1 = Skill(skill_id="sk_1", name="Docker")
        sk2 = Skill(skill_id="sk_2", name="docker")
        dossier.add_skill(sk1)
        dossier.add_skill(sk2)

        reconciler = DossierReconciler()
        report = reconciler.reconcile(dossier)

        exact_props = [p for p in report.proposals if p.issue_type == ReconciliationIssueType.EXACT_DUPLICATE]
        assert len(exact_props) >= 1
        assert "docker" in exact_props[0].summary.lower()

    def test_semantic_duplicate_skills_aliases(self):
        """Detecta duplicado semántico por alias tecnológico (ej. React vs ReactJS)."""
        dossier = MasterDossier(dossier_id="d_sk_alias")
        sk1 = Skill(skill_id="sk_react", name="React")
        sk2 = Skill(skill_id="sk_reactjs", name="ReactJS")
        dossier.add_skill(sk1)
        dossier.add_skill(sk2)

        reconciler = DossierReconciler()
        report = reconciler.reconcile(dossier)

        props = [p for p in report.proposals if p.entity_type == "skill"]
        assert len(props) >= 1
        assert props[0].suggested_action == "merge_skills"

    def test_exact_duplicate_work_experiences(self):
        """Detecta duplicado exacto de experiencia laboral con mismas fechas y cargo."""
        dossier = MasterDossier(dossier_id="d_exp_dup")
        e1 = WorkExperience(experience_id="e1", company="Tech Corp", position="Backend Dev", start_date="2020", end_date="2022")
        e2 = WorkExperience(experience_id="e2", company="Tech Corp LLC", position="Backend Dev", start_date="2020", end_date="2022")
        dossier.add_experience(e1)
        dossier.add_experience(e2)

        reconciler = DossierReconciler()
        report = reconciler.reconcile(dossier)

        props = [p for p in report.proposals if p.entity_type == "work_experience"]
        assert len(props) >= 1
        assert props[0].suggested_action == "merge_experiences"

    def test_semantic_duplicate_certifications(self):
        """Detecta certificaciones con nombres similares en la misma entidad."""
        dossier = MasterDossier(dossier_id="d_cert_sem")
        c1 = Certification(certification_id="c1", name="AWS Solutions Architect Associate", issuing_organization="Amazon")
        c2 = Certification(certification_id="c2", name="AWS Solutions Architect - Associate", issuing_organization="Amazon")
        dossier.add_certification(c1)
        dossier.add_certification(c2)

        reconciler = DossierReconciler()
        report = reconciler.reconcile(dossier)

        props = [p for p in report.proposals if p.entity_type == "certification"]
        assert len(props) >= 1
        assert props[0].suggested_action == "merge_certifications"

    def test_duplicate_education_and_projects(self):
        """Detecta duplicados en educación y proyectos."""
        dossier = MasterDossier(dossier_id="d_edu_prj")
        edu1 = Education(education_id="edu1", institution="Universidad X", degree="Ingeniería")
        edu2 = Education(education_id="edu2", institution="Universidad X", degree="Ingeniería")
        dossier.add_education(edu1)
        dossier.add_education(edu2)

        p1 = Project(project_id="p1", name="ETL Engine", description="Sistema de datos")
        p2 = Project(project_id="p2", name="ETL Engine", description="Motor ETL")
        dossier.add_project(p1)
        dossier.add_project(p2)

        reconciler = DossierReconciler()
        report = reconciler.reconcile(dossier)

        edu_props = [p for p in report.proposals if p.entity_type == "education"]
        prj_props = [p for p in report.proposals if p.entity_type == "project"]
        assert len(edu_props) >= 1
        assert len(prj_props) >= 1


class TestReconcilerCrossEntityAndEvidenceMerging:
    """Pruebas de cruce inter-entidad y propuestas de fusión de evidencias."""

    def test_cross_entity_certification_vs_skill(self):
        """Detecta cuando una certificación también se encuentra registrada como habilidad."""
        dossier = MasterDossier(dossier_id="d_cross")
        cert = Certification(
            certification_id="cert_cka",
            name="Certified Kubernetes Administrator (CKA)",
            issuing_organization="Linux Foundation",
        )
        skill = Skill(
            skill_id="sk_cka",
            name="Certified Kubernetes Administrator (CKA)",
        )
        dossier.add_certification(cert)
        dossier.add_skill(skill)

        reconciler = DossierReconciler()
        report = reconciler.reconcile(dossier)

        cross_props = [p for p in report.proposals if p.issue_type == ReconciliationIssueType.CROSS_ENTITY_DUPLICATE]
        assert len(cross_props) >= 1
        assert "CKA" in cross_props[0].summary

    def test_evidence_merge_proposal_for_multisource_skill(self):
        """Si la misma habilidad proviene de dos documentos distintos, propone fusión de evidencias."""
        dossier = MasterDossier(dossier_id="d_multi_src")
        s1 = DocumentSource(document_id="doc_a", filename="cv_2022.pdf", file_hash_sha256="hashA")
        s2 = DocumentSource(document_id="doc_b", filename="cert_2024.pdf", file_hash_sha256="hashB")
        dossier.add_source(s1)
        dossier.add_source(s2)

        sk1 = Skill(skill_id="sk_py1", name="Python")
        ev1 = Evidence(document_id="doc_a", excerpt="Desarrollador backend en Python")
        sk1.traceability.add_evidence(ev1)
        sk1.traceability.verify(validated_by="Auditor Humano")

        sk2 = Skill(skill_id="sk_py2", name="python")
        ev2 = Evidence(document_id="doc_b", excerpt="Certificado avanzado en Python")
        sk2.traceability.add_evidence(ev2)

        dossier.add_skill(sk1)
        dossier.add_skill(sk2)

        reconciler = DossierReconciler()
        report = reconciler.reconcile(dossier)

        merge_props = [p for p in report.proposals if p.issue_type == ReconciliationIssueType.EVIDENCE_MERGE_PROPOSAL]
        assert len(merge_props) >= 1
        prop = merge_props[0]
        assert prop.suggested_action == "merge_evidences"
        assert set(prop.source_document_ids) == {"doc_a", "doc_b"}
        # Retiene el estado verificado de sk1
        assert prop.proposed_resolution["retained_status"] == VerificationState.VERIFIED.value


class TestReconcilerChronologicalConflictsAndDiscrepancies:
    """Pruebas de solapamientos cronológicos y discrepancias entre documentos."""

    def test_chronological_overlap_between_different_companies(self):
        """Identifica solapamiento significativo (> 60 días) entre dos empleos en empresas distintas."""
        dossier = MasterDossier(dossier_id="d_overlap")
        exp1 = WorkExperience(
            experience_id="exp_co1", company="Empresa Alfa", position="Lead Dev",
            start_date="2020-01", end_date="2022-06"
        )
        exp2 = WorkExperience(
            experience_id="exp_co2", company="Empresa Beta", position="Staff Architect",
            start_date="2021-01", end_date="2023-01"
        )
        dossier.add_experience(exp1)
        dossier.add_experience(exp2)

        reconciler = DossierReconciler()
        report = reconciler.reconcile(dossier)

        overlap_props = [p for p in report.proposals if p.issue_type == ReconciliationIssueType.CHRONOLOGICAL_INCONSISTENCY]
        assert len(overlap_props) >= 1
        assert "solapamiento" in overlap_props[0].summary.lower()
        assert "Empresa Alfa" in overlap_props[0].summary
        assert "Empresa Beta" in overlap_props[0].summary

    def test_source_discrepancy_for_same_role_different_dates(self):
        """Identifica discrepancia de fechas cuando dos documentos afirman períodos distintos para el mismo puesto."""
        dossier = MasterDossier(dossier_id="d_discrepancy")
        exp1 = WorkExperience(
            experience_id="exp_d1", company="Tech Lead Inc", position="Engineering Manager",
            start_date="2018-01", end_date="2020-12"
        )
        exp2 = WorkExperience(
            experience_id="exp_d2", company="Tech Lead Inc", position="Engineering Manager",
            start_date="2019-06", end_date="2021-12"
        )
        dossier.add_experience(exp1)
        dossier.add_experience(exp2)

        reconciler = DossierReconciler()
        report = reconciler.reconcile(dossier)

        disc_props = [p for p in report.proposals if p.issue_type == ReconciliationIssueType.SOURCE_DISCREPANCY]
        assert len(disc_props) >= 1
        assert "discrepancia temporal" in disc_props[0].summary.lower()


class TestReconcilerNonDestructiveInvariant:
    """Verificación formal de la regla fundamental: la reconciliación NO altera el expediente."""

    def test_reconciler_does_not_modify_dossier(self):
        """Garantiza que el MasterDossier permanezca 100% inalterado tras el proceso de conciliación."""
        dossier = MasterDossier(dossier_id="d_immutable")
        src = DocumentSource(document_id="doc_1", filename="cv.pdf", file_hash_sha256="h1")
        dossier.add_source(src)

        sk1 = Skill(skill_id="sk1", name="Docker")
        sk2 = Skill(skill_id="sk2", name="docker")
        dossier.add_skill(sk1)
        dossier.add_skill(sk2)

        # Snapshot del estado antes de conciliar
        json_before = dossier.model_dump_json(indent=2)
        count_skills_before = len(dossier.skills)

        reconciler = DossierReconciler()
        report = reconciler.reconcile(dossier)

        # Verificación post-reconciliación
        json_after = dossier.model_dump_json(indent=2)
        assert json_before == json_after
        assert len(dossier.skills) == count_skills_before

        # Toda propuesta debe exigir confirmación humana
        assert report.total_proposals >= 1
        for p in report.proposals:
            assert p.requires_user_confirmation is True

    def test_reconciler_empty_dossier_returns_zero_proposals(self):
        """Un expediente vacío produce 0 propuestas sin fallar."""
        dossier = MasterDossier(dossier_id="d_empty")
        reconciler = DossierReconciler()
        report = reconciler.reconcile(dossier)
        assert report.total_proposals == 0
        assert report.proposals == []
        assert report.summary_by_type == {}

    def test_reconciler_completely_distinct_entities_returns_zero_proposals(self):
        """Un expediente con entidades disímiles y sin solapamientos produce 0 propuestas."""
        dossier = MasterDossier(dossier_id="d_clean")
        dossier.add_skill(Skill(skill_id="sk1", name="Python"))
        dossier.add_skill(Skill(skill_id="sk2", name="Kubernetes"))
        dossier.add_experience(WorkExperience(
            experience_id="exp1", company="Empresa A", position="Dev", start_date="2018", end_date="2020"
        ))
        dossier.add_experience(WorkExperience(
            experience_id="exp2", company="Empresa B", position="Lead", start_date="2021", end_date="2023"
        ))
        reconciler = DossierReconciler()
        report = reconciler.reconcile(dossier)
        assert report.total_proposals == 0

    def test_non_overlapping_experiences_no_chronological_inconsistency(self):
        """Experiencias consecutivas sin solapamiento no disparan CHRONOLOGICAL_INCONSISTENCY."""
        dossier = MasterDossier(dossier_id="d_seq")
        dossier.add_experience(WorkExperience(
            experience_id="exp1", company="Empresa 1", position="Rol 1", start_date="2018-01", end_date="2019-12"
        ))
        dossier.add_experience(WorkExperience(
            experience_id="exp2", company="Empresa 2", position="Rol 2", start_date="2020-01", end_date="2022-12"
        ))
        reconciler = DossierReconciler()
        report = reconciler.reconcile(dossier)
        chron_props = [p for p in report.proposals if p.issue_type == ReconciliationIssueType.CHRONOLOGICAL_INCONSISTENCY]
        assert len(chron_props) == 0
