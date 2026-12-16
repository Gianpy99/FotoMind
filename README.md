# FotoMind

A local-first personal photo and video library with non-destructive RAW development and
AI-assisted organisation and enhancement. Originals are never modified (ADR-0007).

Product requirements: [docs/product/FotoMind_PRD_v1.1.docx](docs/product/FotoMind_PRD_v1.1.docx).
Current release target: **MVP-0 / EPIC 1 (foundation)**. See [docs/backlog.md](docs/backlog.md).

## Topology (Family Portal hybrid)

| Component     | Runs on                         | Notes                                                           |
| ------------- | ------------------------------- | --------------------------------------------------------------- |
| API + web UI  | Raspberry Pi (Docker container) | Served by Caddy at `photos.borrellofamily.co.uk`, portal auth   |
| PostgreSQL 15 | Raspberry Pi (native, `:5432`)  | Dedicated `fotomind` database and role                          |
| Worker        | Windows PC                      | Next to the photo HDDs and GPU; talks to the API only via HTTPS |
| Desktop app   | Windows PC (Tauri)              | Same React UI as the web app                                    |

Rationale and trade-offs: [ADR-0001](docs/adr/0001-hybrid-deployment-topology.md).

### Family Portal contract

| Item           | Value                                                      |
| -------------- | ---------------------------------------------------------- |
| App id         | `fotomind`                                                 |
| Public URL     | https://photos.borrellofamily.co.uk/                       |
| Host port      | `127.0.0.1:8097` → container `8000`                        |
| Health         | `GET /health` (no login; 200 only when the DB is usable)   |
| Auth           | `portal` (Caddy `app_portal`, `Remote-User` header)        |
| Data volume    | `fotomind-data` → `/app/data`                              |
| Jenkins secret | `fotomind-database-url`                                    |
| Deploy         | Every push to `main` (Jenkins on the Pi polls every 3 min) |

Admin onboarding steps: [docs/operations/family-portal-onboarding.md](docs/operations/family-portal-onboarding.md).

## Repository layout

```
backend/fotomind/      FastAPI modular monolith (api, domain, modules, infrastructure, workers)
database/migrations/   Alembic migrations (run automatically at startup)
apps/web/              React + Vite web UI (served by the API in production)
apps/desktop/          Tauri 2 desktop shell around the same UI
packages/api-client/   Typed API client generated from the OpenAPI schema
packages/ui/           Shared React components
tests/                 Backend unit + integration tests
deployment/            Local, Raspberry Pi and Windows worker assets
docs/                  ADRs, architecture, API conventions, operations, backlog
```

## Development quick start

Prerequisites: Python 3.12+, Node 22 and SSH access to the Pi. **No Docker on the PC.**
Docker checks run in the Pi development space `~/apps/fotomind` through
`scripts/pi-check.ps1`. Rust is only needed for the desktop app. Full guide:
[docs/development.md](docs/development.md).

```powershell
.\scripts\setup-dev.ps1                 # venv + pip install + npm ci + .env
.\.venv\Scripts\fotomind-api            # API on http://127.0.0.1:8000 (/api/docs), DB fotomind_dev on the Pi
npm run dev:web                         # UI on http://localhost:5173
```

Checks:

```powershell
.\.venv\Scripts\ruff check . ; .\.venv\Scripts\ruff format --check .
.\.venv\Scripts\pytest
npm run typecheck ; npm run lint ; npm test ; npm run build
.\scripts\pi-check.ps1                  # docker build --target test on the Pi (same gate as Jenkins)
```

After changing API routes, regenerate the client: `.\scripts\generate-api.ps1`.

## Map and place data

- Map tiles come from OpenStreetMap's public tile servers (© OpenStreetMap contributors, shown on
  every map). Only tile images are fetched by the browser; no photo data leaves the library.
- Place names are resolved offline from a GeoNames extract (CC BY 4.0) committed at
  `backend/fotomind/modules/places/data/places.tsv.gz` (cities with 15,000+ people plus countries).
  Rebuild it with `.\.venv\Scripts\python scripts\build_gazetteer.py`.
- A photo's position is, in order: one set by hand ("Edit info"), the file's GPS, then a tag the
  family confirmed as a place on the Map page. Edits live in the catalogue only; originals are never
  written to.

## Smart search (semantic + optional AI query parser)

- Local semantic search uses **SigLIP 2 ONNX** (`onnx-community/siglip2-base-patch16-224-ONNX`,
  multilingual Italian + English). Models download lazily into `DATA_DIR/models` on first use.
- Index photos from **Sources & jobs → Smart search → Index now** (or `fotomind-worker embed`),
  then toggle **Smart search** next to any search query in the Library.
- Optional AI query understanding (turns natural queries like _"best Rome photos summer 2020"_
  into filters + visual search; disabled by default per ADR-0005): set `AI_QUERY_API_URL`
  (OpenAI-compatible endpoint or local Ollama, e.g. `http://<pc>:11434/v1`), `AI_QUERY_MODEL`
  (default `gpt-4o-mini`), and `AI_QUERY_API_KEY` (if required). Only the search text is sent;
  photos and file paths never leave the system.
