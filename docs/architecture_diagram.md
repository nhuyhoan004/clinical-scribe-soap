# Architecture diagrams

PlantUML source of truth:

- [Component diagram](architecture/component_diagram.puml)
- [Clinical data flow](architecture/clinical_data_flow.puml)

## Component diagram

![Clinical Scribe SOAP component diagram](architecture/rendered/component_diagram.svg)

## Clinical data flow

![Clinical Scribe SOAP clinical data flow](architecture/rendered/clinical_data_flow.svg)

## Render diagrams

From the repository root, run:

```bash
chmod +x scripts/render_architecture_diagrams.sh
./scripts/render_architecture_diagrams.sh
```

This renders sharp, zoomable SVG files to `docs/architecture/rendered/`:

- `component_diagram.svg`
- `clinical_data_flow.svg`

The renderer uses the official `plantuml/plantuml` Docker image. Docker pulls it
on first use. Use PNG only when a raster image is required:

```bash
./scripts/render_architecture_diagrams.sh png
```

The diagrams reflect the current implementation: Next.js/React, FastAPI,
PostgreSQL with pgvector, persistent upload storage, LangGraph clinical-note
workflow, LLM providers, and OpenAI speech-to-text. They intentionally do not
show ChromaDB because it is not a deployed component of the current codebase.

## Admin decision

Admin is included as a separate operational branch because the application has
admin-only account management and audit-log access. It is not part of the
clinical data flow: an admin cannot read transcript or SOAP/other PHI, and
cannot approve or sign a note. The clinician is the required human reviewer.
