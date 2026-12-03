# AEGIS Project Structure

This document describes the current AEGIS codebase and the clean boundary to use when converting the product into a desktop application.

## 1. Product Shape

AEGIS is currently a client-server application with three functional layers:

```text
Desktop or browser client
        |
        v
Next.js investigator console (apps/web)
        |
        v
FastAPI REST API (apps/api)
        |
        +--> PostgreSQL / SQLite database
        +--> Redis job infrastructure
        +--> ML and investigation pipeline (ml)
        +--> local sample data and model artifacts
```

The existing web console can become the desktop user interface. The detection engines and API should remain separate from the UI so they can still run in containers, on a server, or locally inside a desktop bundle.

## 2. Current Repository Layout

```text
AEGIS/
|
|-- apps/
|   |-- api/                         FastAPI backend application
|   |   |-- app/
|   |   |   |-- main.py              API factory and application startup
|   |   |   |-- api/v1/               HTTP route modules
|   |   |   |-- core/                 Settings, security, dependencies
|   |   |   |-- db/                   Async database engine and declarative base
|   |   |   |-- models/               SQLAlchemy entities and enums
|   |   |   |-- schemas/               Request and response contracts
|   |   |   |-- services/              Investigation orchestration and jobs
|   |   |   `-- worker/                Background worker boundary
|   |   |-- alembic/                   Database migrations
|   |   `-- pyproject.toml             Python dependencies and tooling
|   |
|   `-- web/                           Next.js investigator console
|       |-- src/app/                   App Router pages and layouts
|       |-- src/components/             Shared UI and layout components
|       |-- src/lib/                    API client, mock data, utilities
|       |-- src/store/                  Client state
|       |-- package.json                Node dependencies and scripts
|       `-- next.config.js              Next.js configuration
|
|-- ml/                                Detection and intelligence engines
|   |-- preprocessing/                 Input normalization and data quality
|   |-- temporal/                      Velocity rules and transformer sequence analysis
|   |-- behavioral/                    Isolation Forest account profiling
|   |-- graph/                         Network topology and correlation
|   |-- fusion/                        Layer scores and evidence contracts
|   |-- explainability/                SHAP feature attribution
|   |-- verification/                  Ground-truth and claim verification
|   |-- threat_memory/                 Historical pattern retrieval
|   |-- llm/                           Local Ollama intelligence client
|   |-- models/                        Trained model files and registries
|   `-- registry.py                    Model registration and health metadata
|
|-- data/sample/                       Sample CSV input and generator
|-- tests/                             Python pipeline and ingestion tests
|-- scripts/                           Evaluation, setup, documentation, and launch scripts
|-- docker/                            API, web, database, and reverse-proxy images
|-- docs/                              Architecture, evaluation, deployment, and gap reports
|-- docker-compose.yml                 Local multi-service runtime
|-- pytest.ini                         Pytest configuration
|-- vercel.json                        Frontend deployment configuration
`-- README.md                          Project overview and quick start
```

## 3. Runtime Ownership

| Area | Primary entry point | Owns |
|---|---|---|
| Web console | `apps/web/src/app` | Dashboard navigation, case investigation views, data import, graphs, alerts, and account pages |
| Browser API client | `apps/web/src/lib/api.ts` | API calls, authentication header, and offline/demo fallback responses |
| HTTP backend | `apps/api/app/main.py` | FastAPI lifecycle, CORS, route registration, and health endpoint |
| API routes | `apps/api/app/api/v1` | Auth, cases, accounts, transactions, analytics, uploads, and system health endpoints |
| Business orchestration | `apps/api/app/services/pipeline_orchestrator.py` | End-to-end investigation execution and stage results |
| Persistence | `apps/api/app/db`, `apps/api/app/models` | Database connections, tables, migrations, and tenant-scoped records |
| Detection | `ml/*` | Preprocessing, temporal, behavioral, graph, fusion, explainability, verification, memory, and local intelligence |
| Operations | `docker-compose.yml`, `docker/*`, `scripts/*` | Local services, containers, evaluation, and Windows launch workflow |

## 4. Main Request Flow

```text
1. User opens the Next.js dashboard.
2. A page calls apps/web/src/lib/api.ts.
3. The request goes to /api/v1 on the FastAPI service.
4. A route authenticates the request and reads database records.
5. The cases route invokes AegisPipelineOrchestrator for investigations.
6. The orchestrator calls the ML engines in ml/.
7. Evidence is fused, verified, optionally explained by Ollama, and returned.
8. The web console renders the case dossier, trace, graph, and risk evidence.
```

## 5. Important Current Boundaries

### Good boundaries

- `apps/web` is isolated as a deployable Next.js application.
- `apps/api` owns HTTP, authentication, database access, and application services.
- `ml` is split by detection responsibility instead of being one large pipeline file.
- `data`, `tests`, `scripts`, and `docs` are kept outside runtime application packages.

### Boundaries to improve before desktop packaging

1. **ML import path**: `apps/api/app/main.py` currently inserts the repository root into `sys.path` so the API can import `ml`. Replace this with a proper installable Python package or workspace dependency.
2. **API-to-ML dependency**: Keep the public ML contracts in a small package such as `packages/aegis-engine`, and let the API depend on that package rather than on repository-relative imports.
3. **Demo fallback**: Keep mock responses behind an explicit demo mode in `apps/web/src/lib`, rather than silently treating live server failures as successful production responses.
4. **Background jobs**: Define the worker contract before packaging locally. Desktop mode may use an embedded worker process; server mode may use Redis-backed workers.
5. **Model artifacts**: Keep model binaries versioned and loaded through one registry/configuration path. Avoid duplicating the same model files in multiple directories.

## 6. Recommended Desktop Target

Use the existing Next.js UI as the desktop renderer and package it with a thin desktop shell. Tauri is the lighter default for this project; Electron is a valid alternative if Node-native desktop APIs are required.

```text
AEGIS Desktop/
|
|-- apps/
|   |-- desktop/                      Tauri or Electron shell
|   |   |-- commands/                 Start/stop local services and open windows
|   |   `-- permissions/              Filesystem, database, and process permissions
|   |-- web/                          Existing Next.js UI
|   `-- api/                          Existing FastAPI service
|
|-- packages/
|   |-- engine/                       Installable ML and pipeline contracts
|   |-- api-client/                   Typed client shared by web and desktop shell
|   `-- config/                       Shared environment and feature configuration
|
|-- infra/                            Docker and production deployment definitions
|-- data/                             User-imported files and sample fixtures
|-- models/                           Managed model versions and metadata
|-- tests/                            Unit, integration, API, and desktop smoke tests
`-- docs/                             Architecture and operational documentation
```

### Desktop startup modes

- **Local mode**: desktop shell starts the API and worker as managed child processes, then opens the Next.js UI.
- **Connected mode**: desktop shell opens the UI against a configured remote API.
- **Demo mode**: UI uses an explicit demo adapter and never hides a failed live backend connection.

## 7. Safe Refactoring Order

1. Make `ml` installable and remove the `sys.path` mutation from `apps/api/app/main.py`.
2. Introduce typed API client contracts shared by web and desktop.
3. Separate live API, demo mode, and connection-error states in the web client.
4. Add a desktop shell that starts the existing services without moving business logic into the renderer.
5. Add desktop smoke tests for startup, health checks, import flow, investigation flow, and shutdown.
6. Only then consider moving directories or renaming packages.

The current codebase does not need a large file move to become desktop-capable. The highest-value first step is making the Python engine and runtime configuration explicit and installable.
