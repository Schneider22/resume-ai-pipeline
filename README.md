# ResumeAI Pipeline

Sistema modular y auditable de adaptación curricular que analiza ofertas laborales, contrasta requisitos contra un expediente profesional maestro (`MasterDossier`) con trazabilidad documental, genera informes de compatibilidad, audita obligatoriamente cada afirmación (*Fact Checking*) y produce hojas de vida en formato `.docx` compatibles con ATS.

---

## Descripción General

ResumeAI Pipeline automatiza de principio a fin la preparación de una candidatura manteniendo estricto control factual y sin modificar el expediente profesional base:

- **Cero invención de hechos**: toda afirmación curricular generada debe provenir de entidades del `MasterDossier` y contar con evidencia documental.
- **Preservación de estados de verificación**: distingue entre hechos `verified`, `declared`, `pending_confirmation` y `rejected`.
- **Compuerta factual obligatoria**: bloquea la emisión del `.docx` si existen afirmaciones no respaldadas (o pendientes cuando se activa `--strict-verified`).
- **Formato ATS limpio**: genera documentos Word monocolumna, sin tablas, sin encabezados ni gráficos que afecten parsers ATS.

---

## Arquitectura y Flujo de Ejecución (10 Etapas)

El orquestador [`ResumePipelineOrchestrator`](modules/orchestrator.py) integra los módulos de los Incrementos 1 a 5 en secuencia:

1. **Ingesta / validación de vacante** (`JobParser` + `SchemaValidator`): convierte `.txt`, `.pdf` o `.docx` mediante LLM o valida directamente un `.json` contra `schemas/job_schema.json`, persistiendo `job_description.json`.
2. **Extracción de requisitos** (`RequirementExtractor`): normaliza habilidades, herramientas, responsabilidades, educación, idiomas y certificaciones en `JobRequirement`.
3. **Carga read-only del expediente** (`MasterDossierRepository`): lee `master_dossier.json` sin alterarlo ni reescribirlo, registrando su hash SHA-256 inicial.
4. **Recuperación de evidencias** (`MatchingRetriever` / `DossierQueryAdapter`): localiza experiencias, logros, habilidades, educación, certificaciones y proyectos relevantes.
5. **Matching y compatibilidad** (`MatchingEngine`): evalúa cobertura y puntaje ponderado (`demonstrated`, `partially_demonstrated`, `weak_evidence`, `not_demonstrated`).
6. **Informe trazable de compatibilidad** (`CompatibilityReportGenerator`): genera `matching_report.json` y `compatibility_report.md` con coincidencias, brechas y referencias documentales.
7. **Adaptación curricular** (`ResumeTailor`): selecciona y ordena contenido del dossier construyendo `tailored_proposal.json` e índice de afirmaciones (`claims_index`).
8. **Auditoría factual obligatoria** (`FactChecker`): valida cada afirmación y genera `fact_check_audit.json`.
9. **Generación DOCX ATS** (`AtsDocxBuilder`): ensambla el documento `.docx` únicamente si supera la compuerta factual.
10. **Validación de entrega y resumen** (`PipelineExecutionResult`): verifica inmutabilidad SHA-256 del dossier y persiste `pipeline_summary.json`.

---

## Requisitos de Entorno

- **Python**: `3.12+` (validado en producción/desarrollo local con `Python 3.14.4`).
- **Dependencias Python**: declaradas en `requirements.txt` (incluyendo `pydantic>=2.12.5,<3.0.0`, `python-docx>=1.2.0`, `PyMuPDF>=1.26.3`, `jsonschema>=4.25.0`, `google-genai>=1.28.0`, `openai>=1.95.0`).
- **OCR opcional**: `Tesseract OCR` en el `PATH` del sistema operativo si se requiere extraer texto de PDFs escaneados basados únicamente en imágenes.

---

## Instalación

```bash
python -m venv .venv
```

En Windows (PowerShell):

```powershell
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

En Linux / macOS:

```bash
source .venv/bin/activate
pip install -r requirements.txt
```

---

## Configuración de Credenciales (`.env`)

Cree un archivo `.env` en la raíz a partir de `.env.example` (nunca suba `.env` al repositorio):

```dotenv
LLM_PROVIDER=GEMINI
GEMINI_API_KEY=YOUR_GEMINI_API_KEY
GEMINI_MODEL=gemini-2.5-flash
OPENAI_API_KEY=
OPENAI_MODEL=gpt-5
TEMPERATURE=0.2
MAX_TOKENS=4000
LOG_LEVEL=INFO
```

> **Nota para ejecución offline**: si ingresa una oferta laboral ya estructurada en `.json` (`--job oferta.json`), los comandos `run` y `status` se ejecutan íntegramente en local sin requerir claves LLM en `.env`. Las claves son necesarias únicamente al parsear texto libre (`.txt`, `.pdf`, `.docx`) con LLM en `run` o `parse-job`.

---

## Formatos de Entrada

- **Oferta laboral (`--job`)**:
  - `.txt`, `.pdf`, `.docx` (procesados con `JobParser` usando proveedor LLM configurado), o
  - `.json` ya estructurado conforme a `schemas/job_schema.json`.
- **Expediente maestro (`--dossier`)**:
  - Ruta a `master_dossier.json` o al directorio que lo contiene, construido mediante el pipeline del Incremento 2 (`MasterDossierPipeline`).

---

## Uso CLI (`app.py`)

Consulte las opciones disponibles:

```bash
python app.py --help
```

### 1. Ejecutar el flujo completo E2E (`run`)

```bash
python app.py run \
  --job tests/fixtures/sample_job_response.json \
  --dossier path/to/master_dossier.json \
  --output-dir output/run_demo \
  --filename resume_tailored.docx
```

Opciones principales de `run`:

- `--only-verified`: incluye únicamente hechos en estado `verified` dentro de la propuesta curricular.
- `--strict-verified`: exige que todas las afirmaciones auditadas sean `verified` (bloquea con código de salida `3` si hay afirmaciones `pending_confirmation` o `declared`).
- `--logs-dir <dir>`: redirige los logs de ejecución a un directorio específico.
- `--json`: imprime en `stdout` el objeto completo `PipelineExecutionResult` en JSON.

Códigos de salida:

- `0`: ejecución exitosa y DOCX entregable generado.
- `1`: error de validación, entrada faltante o falla en el pipeline.
- `3`: ejecución bloqueada por `FactChecker` (afirmaciones no respaldadas o pendientes en modo estricto; no se emite DOCX).

### 2. Consultar resultados de una ejecución (`status`)

```bash
python app.py status --output-dir output/run_demo
python app.py status --summary output/run_demo/pipeline_summary.json --json
```

### 3. Parsear únicamente una vacante (`parse-job`)

```bash
python app.py parse-job --job input/job_offer.txt --output-dir output
```

---

## Estructura de Salidas Generadas

Cada ejecución en `--output-dir` produce los siguientes artefactos:

```text
<output-dir>/
├── job_description.json        # Vacante estructurada y validada contra job_schema.json
├── matching_report.json        # Resultado completo de matching, scoring y evidencias
├── compatibility_report.md     # Informe legible en Markdown de cobertura y brechas
├── tailored_proposal.json      # Propuesta curricular optimizada y su claims_index
├── fact_check_audit.json       # Dictamen de FactChecker por cada afirmación
├── <resume_adapted>.docx       # Hoja de vida ATS generada (omitida si hay bloqueo)
└── pipeline_summary.json       # Resumen auditable de etapas, hashes y estado final
```

---

## Ejemplo con Datos Sintéticos

El repositorio incluye datos sintéticos listos para pruebas en `tests/fixtures/` (como `sample_job.txt` y `sample_job_response.json`). Al ejecutar el CLI con un `master_dossier.json` sintético y `tests/fixtures/sample_job_response.json`:

1. El orquestador valida la vacante sin llamadas externas.
2. Calcula el puntaje global de compatibilidad (`0.0` a `100.0`) y las brechas por requisito en `compatibility_report.md`.
3. Audita cada afirmación en `fact_check_audit.json` antes de crear el `.docx`.
4. Entrega el `.docx` únicamente cuando no hay afirmaciones inventadas ni incumplimiento de `--strict-verified`.

---

## Pruebas Automatizadas

La suite excluye por defecto llamadas a APIs externas (`-m "not live"` en `pytest.ini`):

```bash
python -m pytest -v
```

Ejecutar solo pruebas unitarias o solo integración E2E:

```bash
python -m pytest tests/unit -v
python -m pytest tests/integration/test_mvp_e2e.py -v
```

---

## Licencia

MIT License
