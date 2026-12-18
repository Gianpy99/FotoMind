# Backlog

Source: PRD v1.1 §12. Status: ✅ done · 🟡 partial · ⬜ todo.
Topology differences from the PRD are covered in [ADR-0001](adr/0001-hybrid-deployment-topology.md).

## EPIC 0: Decisions and environment

- ✅ 0.1 Confirm Windows host CPU/GPU/RAM and NVMe cache space (i7-14700KF, 64 GB RAM, NVIDIA GTX 1660 SUPER 6 GB)
- 🟡 0.2 Record versions (dev: Python 3.13, Node 22, Docker 28; Pi: Debian 12 aarch64)
- ✅ 0.3 Inspect the Pi: Debian 12, PostgreSQL 15 native on **5432**, 8 GB RAM, NVMe
- ✅ 0.4 Validate DB access from the container (`pg_hba` for the Docker subnet) and the firewall
- ✅ 0.5 ADRs for deployment and job execution (ADR-0001 … 0007)

## EPIC 1: Repository and vertical slice

- ✅ 1.1 Monorepo (backend, apps, packages, database, deployment, docs)
- ✅ 1.2 FastAPI health endpoints (`/health`, `/api/v1/health`, `/api/v1/system/status`)
- ✅ 1.3 React web shell (served by the API)
- ✅ 1.4 Tauri desktop shell (builds `fotomind-desktop.exe` + NSIS installer on Windows; remote-auth spike in ADR-0003)
- ✅ 1.5 Shared API client/types generated from OpenAPI
- ✅ 1.6 Configuration and secrets (env vars, Jenkins credentials, `.env.example`)
- ✅ 1.7 Structured JSON logs to stdout
- ✅ 1.8 CI pipeline (Jenkinsfile, Docker `test` stage)
- ✅ 1.9 Dev setup docs

## EPIC 2: Database foundation

- ✅ 2.1 Dedicated `fotomind` DB/user on the Pi ([script](../deployment/raspberry-pi/create-database.sql)) +
  dev/test DBs for the `fotomind_dev` role ([script](../deployment/raspberry-pi/create-dev-databases.sql))
- ✅ 2.2 Network policy (`pg_hba`, LAN only)
- ✅ 2.3 SQLAlchemy models + migrations `0002_catalog` (storage_root, media_asset, media_file, job; ADR-0002)
  and `0003_organise` (tag, asset_tag, album, album_asset, root exclusions, trigram indexes)
- ✅ 2.4 Alembic baseline (`pg_trgm`)
- ✅ 2.5 Health/readiness checks
- ⬜ 2.6 pgvector spike (ADR-0006)
- ⬜ 2.7 Dump/restore rehearsal ([runbook](operations/database-backup-restore.md))
- ✅ Worker authentication (portal login + `X-FotoMind-Worker-Token`) + `/api/v1/worker/*` endpoints

## EPIC 3: Storage and import

- ✅ 3.1 Storage-root registration (`fotomind-worker roots add`)
- ✅ 3.2 Volume identity (Windows volume serial)
- ✅ 3.3 Path normalisation/security (relative POSIX paths, no `..`/drives)
- ✅ 3.4 Scanner (JPEG, PNG, TIFF incl. 16-bit, CR2/CR3, ARW, MP4/MOV; incremental by size+mtime)
- ✅ 3.4b Per-root exclusion patterns (LIB-003; editable in Sources, pruned during scan, excluded files
  removed from the catalogue)
- ✅ 3.4c Root relocation (`fotomind-worker roots move <root> <new path>`) keeps catalogue state
- ✅ 3.5 Restartable import jobs (queue, claim with `SKIP LOCKED`, heartbeat, stale reclaim, cancel)
- ✅ 3.6 SHA-256 per file
- ✅ 3.7 Duplicates & pairing: identical content shares one asset and moves are tracked; same-folder,
  same-stem RAW+JPEG pairs share one asset (`RAW+JPG`)
- ✅ 3.8 EXIF (capture time, camera, lens, exposure, dimensions, orientation; video duration, codec,
  bitrate, audio, creation time; VID-002/005), GPS position from photos (EXIF GPS IFD) and videos
  (ISO 6709 tags); files read by an older extractor are re-read on the next scan
- ✅ 3.9 Thumbnails (512 px grid) and larger viewer previews (1600 px) uploaded to the Pi data volume
- ✅ 3.10 Missing-file detection (unseen files → `missing`; offline root → `offline`)

## EPIC 4: Library UX

- ✅ 4.1 Grid
- ✅ 4.2 Viewer (uses 1600 px preview with thumbnail fallback; full-resolution direct from PC planned)
- ✅ 4.3 Metadata panel
- ✅ 4.4 Filters/sort/pagination (search, type, min rating, tag, camera, year, album; newest/oldest;
  paging)
- ✅ 4.5 Ratings (0–5 stars, keys 0–5 in the viewer) and tags (case-insensitive), single + bulk edit
- ✅ 4.6 Albums (create/rename/delete, add/remove in bulk, cover; never deletes media)
- ✅ 4.7 Job progress UI (Sources & jobs)
- ✅ 4.8 LAN/remote web access (photos.borrellofamily.co.uk via the portal)
- ✅ 4.9 Keyboard navigation (←/→/Esc in grid and viewer, Ctrl+K search, 0–5 rate)
- ✅ 4.10 App shell per [design system v1.0](product/FotoMind_Design_System_v1.0.md): workspace
  tabs, sidebar, docked inspector, status bar, month-grouped grid, density slider, dark/light theme,
  responsive down to a bottom-sheet inspector
- ✅ 4.11 Map (OpenStreetMap tiles, clustered thumbnails, "in this area" strip, honours search):
  positions from file GPS, set by hand, or from tags confirmed as places (offline GeoNames gazetteer;
  suggestions need a one-time confirm because many words are also town names)
- ✅ 4.12 Edit info, single and bulk (LIB-007/008): title, description, date set or shift (camera
  clock fix), location set/remove, camera/lens; catalogue-only, survives rescans, "edited" marks and
  per-field restore from the file
- ✅ 4.13 Timeline nested as collapsible year › month › (ISO calendar week (CW) or day), grouping
  remembered per device, with a "select all" at every level that also pages in the rest of a
  section split across pages

## EPIC 5: Search

- ✅ 5.1 Metadata query API (`/assets?q=…` + facets)
- ✅ 5.2 Full-text/trigram (`ILIKE` over name, title, description, place, camera, lens, path, tags with `pg_trgm` indexes) + hybrid semantic/keyword ranking
- ✅ 5.3 Embedding benchmark (multilingual SigLIP 2 ONNX `onnx-community/siglip2-base-patch16-224-ONNX`: 768-dim, ~91 ms/img, ~53 ms/query, Italian + English)
- ✅ 5.4 Embedding worker (`embed_library` job + `fotomind-worker embed`, embeds from 512 px thumbnails)
- ✅ 5.5 Vector storage/search (portable `asset_embedding` `BYTEA` table + NumPy cosine ranking; no `pgvector` required, ADR-0006)
- ✅ 5.6 Semantic search UI (**Smart search** toggle in Library + opt-in OpenAI-compatible/Ollama AI query parser, ADR-0005)
- ✅ 5.7 Reindex strategy (model-versioned `asset_embedding` PK + **Index now** / **Re-index all** in Sources & jobs)

## EPIC 6: RAW and conventional development

- ✅ 6.1 CR2/ARW/JPEG samples: one Sony ARW (6024×4024) and one Canon CR2 (5208×3476) from the
  library checked against their embedded camera JPEGs (kept out of the repo); these are the only
  camera bodies in use, other photos are phone JPEGs
- ✅ 6.2 rawpy/LibRaw adapter behind the `DevelopEngine` port (ADR-0004): linear 16-bit decode,
  half-size decode for previews, float32 NumPy pipeline `fotomind-pipeline 1`; JPEG/TIFF/PNG
  sources go through the same pipeline. Real-RAW findings: LibRaw `Blend` highlights rendered
  ~1.4 EV dark with magenta clipped highlights, so decoding uses `Clip`, plus a RAW-only base look
  (+1.3 EV baseline, highlight shoulder, S-curve; `fotomind-pipeline 2`). 2048 px preview ≈ 0.4–0.9 s
  cold / 0.2 s cached, full-size render ≈ 1.5–1.8 s on the PC
- ✅ 6.3 RawTherapee spike: `rawtherapee-cli` adapter that writes a `.pp3` from the recipe
  (exposure, contrast, saturation, shadows/highlights, rotate/flip/straighten, Lensfun). Verified
  with RawTherapee 5.13 (installed via `winget install RawTherapee.RawTherapee`) on the 6.1 files:
  rotation sign, Lensfun auto, ~1 s previews / ~1.9 s full size
- ✅ 6.4 Quality comparison on the two camera bodies in use (Sony ARW, Canon CR2; phone photos
  are JPEG). LibRaw base look is closest to the camera JPEGs; RawTherapee gets a fixed RAW base
  look (+0.9 EV, highlight compression 50, contrast +5) matching LibRaw within ~0.03 on the
  10th/50th/90th percentiles, and is the engine with lens correction
- ✅ 6.5 Edit-settings schema `DevelopSettings` v1 (strict, canonical JSON, sha256 render key)
- ✅ 6.6 Preview renderer: `render_edit` jobs (priority over scans, superseded renders cancelled,
  long-poll claim) upload a 2048 px preview tagged with the engine version
- ✅ 6.7 Edit history: named versions (`edit_session`) with linear undo/redo steps (`edit_step`),
  jump to any step, duplicate and reset
- ✅ 6.8 JPEG/TIFF export: 8-bit JPEG or 8/16-bit TIFF with sRGB ICC, written to
  `FOTOMIND_EXPORT_DIR` on the PC (never inside a storage root, never overwriting), recorded in
  `edit_export` with the full recipe and engine version
- ✅ 6.10 Auto develop: per-photo analysed starting edit (white balance from near-neutral
  mid-tones, exposure to a mid-grey median, highlight/shadow recovery from clipping, contrast and
  saturation from spread/chroma; half strength for phone JPEGs), saved as an "Auto" version with
  a preview. Runs from the Library selection bar and on new photos after each scan
  (`AUTO_DEVELOP_ON_IMPORT`); photos that already have edits are skipped.
- ✅ 6.11 Developed versions in the Library: tiles, inspector and Develop filmstrip show the
  current edit (latest version with a preview; the worker uploads a 512 px tile) with an
  "Edited" badge; the viewer shows it too, with a toggle (or `\`) for the original. The bulk
  Auto develop notice follows the job and reports the result.
- ✅ 6.12 Classic develop tools (no AI), shared by both engines (`imaging.finishing`, applied on
  the rendered image after crop/resize): whites/blacks, vibrance, clarity/texture/dehaze (dark
  channel prior), point tone curve (RGB + per channel, monotone cubic), HSL colour mixer (8
  bands), black & white with a per-band mix and filter presets, colour grading (shadows /
  midtones / highlights + balance), wavelet ("à trous") luminance + colour noise reduction,
  masked sharpening, post-crop vignette and deterministic film grain. Plain NumPy (no SciPy).
  Recipes that do not use them keep their render keys. Auto develop now uses vibrance and, for
  RAW, light capture sharpening, colour NR and luminance NR scaled by EXIF ISO.
- ✅ 6.13 Modern develop controls (UI only, same recipes): slim one-row sliders whose tracks show
  their effect (cold→warm, dark→light…; double-click resets), an 8-fader colour-band mixer for
  HSL and the black & white mix (drag across faders, keyboard accessible), preset chips for B&W
  filters, colour wheels for grading (angle = hue, distance = strength) and a targeted
  adjustment tool: drag up/down on the photo to change the bands of the colour under the
  pointer (sampled from the original preview, mapped back through crop/straighten/flip/rotate).
- ✅ 6.14 "Auto" button in the Develop panel: the PC analyses the photo (`analyse_edit` job, claimed
  ahead of batch work) and the result (white balance, exposure, tone, vibrance, detail) is applied
  to the current version as one undoable "Auto" step, keeping crop, curves, B&W and effects.
  Works on photos that already have edits; the white-balance radio is now labelled "Auto WB".
- ✅ 6.9 Lens profiles in the LibRaw engine: lensfunpy (Lensfun 0.3.4 database) matched from the
  EXIF body/lens/focal/aperture; vignetting on linear light, then distortion + colour fringing
  with auto-scale (no empty corners). Verified on the 6.1 files: Sony FE 24-70 F4 on A7 II
  (distortion + TCA; geometry matches RawTherapee's Lensfun render, edge correlation 0.99 vs 0.27
  uncorrected) and Canon EF 50 STM on 100D (vignetting). Lensfun has no vignetting data for the
  FE 24-70 nor distortion data for the EF 50 STM (same in RawTherapee's database); the render
  reports what was not available. ~+1 s per preview (cached), ~+4–5 s full size
- ✅ Develop workspace UI: versions, engine picker, grouped sliders with numeric input and resets,
  before/after (`\`), undo/redo (Ctrl+Z/Ctrl+Y), clickable history, export panel

## EPIC 7: AI enhancement

⬜ 7.1 Task/provider contracts · 7.2 Local runtime benchmark · 7.3–7.6 Deblur/upscale/denoise/face
restoration benchmarks · 7.7 Closed-eye spike · 7.8 Cloud consent UX · 7.9 Job orchestration ·
7.10 Before/after review · 7.11 Provenance/cost records

## EPIC 8: Backup and operations

⬜ 8.1 Media manifest export · 8.2 DB backup automation · 8.3 Offsite backup · 8.4 Checksum
verification · 8.5 Restore test · 8.6 Backup dashboard · 8.7 Disk health/space reporting

## EPIC 9: People and identity

⬜ 9.1 Domain models · 9.2 Migrations · 9.3 People UI · 9.4 Local face detector · 9.5 Review queue ·
9.6 Embedding benchmark/thresholds · 9.7 Embeddings from confirmed samples · 9.8 Candidate
matching · 9.9 Corrections/deletion · 9.10 Privacy controls/audit · 9.11 Synthetic fixtures
