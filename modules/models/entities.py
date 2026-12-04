"""Modelos de dominio que representan las entidades del expediente profesional maestro."""

from typing import List, Optional
from pydantic import BaseModel, ConfigDict, Field, model_validator

from modules.models.dates import is_current_indicator, validate_date_range
from modules.models.traceability import TraceabilityRecord


class Achievement(BaseModel):
    """Logro profesional cuantificable o hito relevante alcanzado."""

    model_config = ConfigDict(validate_assignment=True, extra="forbid")

    achievement_id: str = Field(description="Identificador único del logro")
    description: str = Field(description="Descripción del logro alcanzado")
    context: Optional[str] = Field(
        default=None, description="Contexto situacional o problema abordado"
    )
    quantifiable_result: Optional[str] = Field(
        default=None, description="Resultado cuantificable (ej. reducción del 30% en latencia)"
    )
    kpi_metric: Optional[str] = Field(
        default=None, description="Métrica clave o indicador KPI asociado"
    )
    technologies: List[str] = Field(
        default_factory=list, description="Tecnologías o herramientas empleadas para el logro"
    )
    traceability: TraceabilityRecord = Field(
        default_factory=TraceabilityRecord,
        description="Trazabilidad y respaldo documental del logro",
    )

    @model_validator(mode="after")
    def validate_non_empty(self) -> "Achievement":
        if not self.achievement_id or not self.achievement_id.strip():
            raise ValueError("achievement_id no puede ser vacío.")
        if not self.description or not self.description.strip():
            raise ValueError("description no puede ser vacía.")
        return self


class WorkExperience(BaseModel):
    """Experiencia laboral desempeñada en una empresa u organización."""

    model_config = ConfigDict(validate_assignment=True, extra="forbid")

    experience_id: str = Field(description="Identificador único de la experiencia")
    company: str = Field(description="Nombre de la empresa u organización")
    position: str = Field(description="Cargo o título desempeñado")
    start_date: str = Field(description="Fecha de inicio (YYYY, YYYY-MM o YYYY-MM-DD)")
    end_date: Optional[str] = Field(
        default=None,
        description="Fecha de finalización o indicador de actualidad (ej. 'Present', 'Actualidad')",
    )
    is_current: bool = Field(
        default=False, description="Indica si es el empleo o posición actual"
    )
    location: Optional[str] = Field(
        default=None, description="Ubicación geográfica o modalidad (remoto/híbrido/presencial)"
    )
    employment_type: Optional[str] = Field(
        default=None,
        description="Tipo de relación laboral (tiempo completo, contrato, freelance, etc.)",
    )
    responsibilities: List[str] = Field(
        default_factory=list, description="Funciones y responsabilidades principales"
    )
    achievements: List[Achievement] = Field(
        default_factory=list, description="Logros verificables obtenidos durante esta experiencia"
    )
    technologies_used: List[str] = Field(
        default_factory=list, description="Stack tecnológico utilizado en el puesto"
    )
    traceability: TraceabilityRecord = Field(
        default_factory=TraceabilityRecord,
        description="Trazabilidad y respaldo documental de la experiencia",
    )

    @model_validator(mode="after")
    def validate_experience(self) -> "WorkExperience":
        if not self.experience_id or not self.experience_id.strip():
            raise ValueError("experience_id no puede ser vacío.")
        if not self.company or not self.company.strip():
            raise ValueError("company no puede ser vacío.")
        if not self.position or not self.position.strip():
            raise ValueError("position no puede ser vacío.")
        if not self.start_date or not self.start_date.strip():
            raise ValueError("start_date no puede ser vacío.")

        # Si el end_date indica actualidad, marcar is_current defensivamente
        if is_current_indicator(self.end_date) and not self.is_current:
            self.is_current = True

        validate_date_range(
            self.start_date,
            self.end_date,
            is_current=self.is_current,
            context=f"experiencia '{self.experience_id}'",
        )

        # Validar identificadores únicos de logros dentro de la experiencia
        ach_ids = [a.achievement_id for a in self.achievements]
        if len(ach_ids) != len(set(ach_ids)):
            seen = set()
            duplicates = {x for x in ach_ids if x in seen or seen.add(x)}
            raise ValueError(
                f"Identificadores de logro duplicados en experiencia '{self.experience_id}': {duplicates}"
            )

        return self


class Education(BaseModel):
    """Estudios formales, carreras de pregrado, posgrado o tecnicaturas."""

    model_config = ConfigDict(validate_assignment=True, extra="forbid")

    education_id: str = Field(description="Identificador único del registro de educación")
    institution: str = Field(description="Universidad o institución académica")
    degree: str = Field(description="Título o grado académico obtenido o cursado")
    field_of_study: Optional[str] = Field(
        default=None, description="Área o especialidad de estudio"
    )
    start_date: Optional[str] = Field(
        default=None, description="Fecha de inicio (YYYY, YYYY-MM o YYYY-MM-DD)"
    )
    end_date: Optional[str] = Field(
        default=None, description="Fecha de graduación o conclusión"
    )
    is_completed: bool = Field(
        default=True, description="Indica si los estudios fueron completados"
    )
    grade_or_gpa: Optional[str] = Field(
        default=None, description="Promedio académico o nota destacada"
    )
    honors: List[str] = Field(
        default_factory=list, description="Distinciones, menciones de honor o becas"
    )
    traceability: TraceabilityRecord = Field(
        default_factory=TraceabilityRecord,
        description="Trazabilidad y respaldo documental del título",
    )

    @model_validator(mode="after")
    def validate_education(self) -> "Education":
        if not self.education_id or not self.education_id.strip():
            raise ValueError("education_id no puede ser vacío.")
        if not self.institution or not self.institution.strip():
            raise ValueError("institution no puede ser vacío.")
        if not self.degree or not self.degree.strip():
            raise ValueError("degree no puede ser vacío.")

        validate_date_range(
            self.start_date,
            self.end_date,
            context=f"educación '{self.education_id}'",
        )
        return self


class Certification(BaseModel):
    """Certificación profesional, credencial o licencia técnica."""

    model_config = ConfigDict(validate_assignment=True, extra="forbid")

    certification_id: str = Field(description="Identificador único de la certificación")
    name: str = Field(description="Nombre oficial de la certificación")
    issuing_organization: str = Field(
        description="Organización, academia o entidad emisora (ej. AWS, Google)"
    )
    issue_date: Optional[str] = Field(
        default=None, description="Fecha de expedición (YYYY, YYYY-MM o YYYY-MM-DD)"
    )
    expiration_date: Optional[str] = Field(
        default=None, description="Fecha de caducidad"
    )
    credential_id: Optional[str] = Field(
        default=None, description="Número o ID de la credencial emitida"
    )
    verification_url: Optional[str] = Field(
        default=None, description="Enlace público de comprobación o insignia digital"
    )
    does_not_expire: bool = Field(
        default=False, description="Indica si la certificación no tiene caducidad"
    )
    traceability: TraceabilityRecord = Field(
        default_factory=TraceabilityRecord,
        description="Trazabilidad y respaldo documental de la certificación",
    )

    @model_validator(mode="after")
    def validate_certification(self) -> "Certification":
        if not self.certification_id or not self.certification_id.strip():
            raise ValueError("certification_id no puede ser vacío.")
        if not self.name or not self.name.strip():
            raise ValueError("name no puede ser vacío.")
        if not self.issuing_organization or not self.issuing_organization.strip():
            raise ValueError("issuing_organization no puede ser vacío.")

        if self.does_not_expire and self.expiration_date:
            raise ValueError(
                f"Certificación '{self.certification_id}': does_not_expire es True pero se proporcionó expiration_date ('{self.expiration_date}')."
            )

        validate_date_range(
            self.issue_date,
            self.expiration_date,
            context=f"certificación '{self.certification_id}'",
        )
        return self


class Skill(BaseModel):
    """Habilidad técnica o blanda demostrable."""

    model_config = ConfigDict(validate_assignment=True, extra="forbid")

    skill_id: str = Field(description="Identificador único de la habilidad")
    name: str = Field(description="Nombre de la competencia o habilidad")
    category: Optional[str] = Field(
        default=None,
        description="Categoría (ej. Languages, Frameworks, Cloud, Databases, Soft Skills)",
    )
    proficiency_level: Optional[str] = Field(
        default=None, description="Nivel de dominio (Beginner, Intermediate, Advanced, Expert)"
    )
    years_of_experience: Optional[float] = Field(
        default=None, ge=0.0, description="Años de experiencia demostrables"
    )
    last_used: Optional[str] = Field(
        default=None, description="Año o fecha más reciente de uso"
    )
    traceability: TraceabilityRecord = Field(
        default_factory=TraceabilityRecord,
        description="Trazabilidad y respaldo documental de la habilidad",
    )

    @model_validator(mode="after")
    def validate_skill(self) -> "Skill":
        if not self.skill_id or not self.skill_id.strip():
            raise ValueError("skill_id no puede ser vacío.")
        if not self.name or not self.name.strip():
            raise ValueError("name no puede ser vacío.")
        return self


class Project(BaseModel):
    """Proyecto destacado personal, académico o profesional."""

    model_config = ConfigDict(validate_assignment=True, extra="forbid")

    project_id: str = Field(description="Identificador único del proyecto")
    name: str = Field(description="Nombre del proyecto")
    description: str = Field(description="Descripción del objetivo y alcance del proyecto")
    role: Optional[str] = Field(
        default=None, description="Rol o función desempeñada en el proyecto"
    )
    architecture_summary: Optional[str] = Field(
        default=None, description="Resumen de diseño técnico o arquitectónico"
    )
    technologies: List[str] = Field(
        default_factory=list, description="Lista de tecnologías aplicadas"
    )
    results: Optional[str] = Field(
        default=None, description="Resultados, impacto o métricas obtenidas"
    )
    url: Optional[str] = Field(
        default=None, description="Repositorio, demo o enlace público del proyecto"
    )
    start_date: Optional[str] = Field(
        default=None, description="Fecha de inicio (YYYY, YYYY-MM o YYYY-MM-DD)"
    )
    end_date: Optional[str] = Field(
        default=None, description="Fecha de culminación o entrega"
    )
    traceability: TraceabilityRecord = Field(
        default_factory=TraceabilityRecord,
        description="Trazabilidad y respaldo documental del proyecto",
    )

    @model_validator(mode="after")
    def validate_project(self) -> "Project":
        if not self.project_id or not self.project_id.strip():
            raise ValueError("project_id no puede ser vacío.")
        if not self.name or not self.name.strip():
            raise ValueError("name no puede ser vacío.")
        if not self.description or not self.description.strip():
            raise ValueError("description no puede ser vacía.")

        validate_date_range(
            self.start_date,
            self.end_date,
            context=f"proyecto '{self.project_id}'",
        )
        return self


class ProfessionalIdentity(BaseModel):
    """Información de identidad, titular profesional y datos de contacto."""

    model_config = ConfigDict(validate_assignment=True, extra="forbid")

    full_name: str = Field(description="Nombre y apellidos del profesional")
    professional_headline: Optional[str] = Field(
        default=None, description="Titular profesional principal (ej. 'Senior ML Engineer')"
    )
    primary_summary: Optional[str] = Field(
        default=None, description="Resumen o perfil profesional sintético"
    )
    email: Optional[str] = Field(default=None, description="Correo electrónico de contacto")
    phone: Optional[str] = Field(default=None, description="Teléfono de contacto")
    location: Optional[str] = Field(
        default=None, description="Ciudad, país o región de residencia"
    )
    linkedin: Optional[str] = Field(default=None, description="Enlace al perfil de LinkedIn")
    github: Optional[str] = Field(default=None, description="Enlace al perfil de GitHub")
    portfolio: Optional[str] = Field(default=None, description="Sitio web o portafolio personal")
    target_roles: List[str] = Field(
        default_factory=list, description="Roles objetivo a los que aspira"
    )
    core_domains: List[str] = Field(
        default_factory=list, description="Áreas o industrias principales de especialización"
    )
    traceability: TraceabilityRecord = Field(
        default_factory=TraceabilityRecord,
        description="Trazabilidad documental de la identidad profesional",
    )

    @model_validator(mode="after")
    def validate_identity(self) -> "ProfessionalIdentity":
        if not self.full_name or not self.full_name.strip():
            raise ValueError("full_name no puede ser una cadena vacía.")
        return self
