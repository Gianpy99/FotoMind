# ADR-0004: RAW engine behind an adapter

- Status: Accepted
- Date: 2026-11-02 (accepted 2026-12-18 with EPIC 6 foundations)

## Decision

RAW decoding and development (DEV requirements) live behind an `imaging` module port
(`RawDecoder` / `Renderer`). The first adapter will be LibRaw (via `rawpy`) on the Windows
worker. Edit recipes are engine-agnostic parameters (exposure, white balance, tone,
crop, …) plus an engine id and version. When an engine changes its output, the recipe
version changes too.

## Consequences

- The engine can be swapped for darktable-cli, RawTherapee or a GPU pipeline without
  changing the stored recipes.
- Renders are reproducible only for the same engine version, so previews record which
  engine version produced them.
- RAW work never runs on the Pi.

## Implementation notes (EPIC 6 foundations)

- The port is `fotomind.modules.imaging.engine.DevelopEngine.render(RenderRequest) -> Rendered`
  (float32 sRGB pixels plus `engine_id`, `engine_version`, `warnings`). Encoding to JPEG/TIFF is
  separate (`imaging.encode`), so every engine shares the same export path.
- The recipe is `fotomind.modules.editing.settings.DevelopSettings` (schema `version` 1).
  `render_key = sha256(canonical settings + engine id)` identifies a render; previews store the
  key and engine version so a stale preview is detectable.
- `libraw` (default): rawpy decodes to linear 16-bit sRGB (camera white balance, no auto-bright);
  FotoMind's own NumPy pipeline (`fotomind-pipeline 1`) applies white balance shift, exposure,
  tone, saturation and geometry. The engine version string includes the pipeline, rawpy and
  LibRaw versions. Lens correction (EPIC 6.9) uses lensfunpy: the profile is matched from EXIF
  (make, model, lens, focal length, aperture), vignetting is corrected on the linear decode, then
  distortion and transverse CA through a per-channel bilinear remap with Lensfun auto-scale. The
  corrected decode is cached with the preview source; the engine version adds the Lensfun version.
  Missing EXIF, an unknown lens or partial calibration data is reported as a render warning.
  Pipeline 2 (validated on real ARW/CR2 files): highlights are decoded with LibRaw `Clip`
  (`Blend` darkened the image ~1.4 EV and left clipped highlights magenta), and RAW sources get a
  fixed base look (+1.3 EV baseline, extended-Reinhard shoulder mapping sensor clip to white,
  S-curve) before the recipe's tone controls. Rendered sources (JPEG/TIFF) skip it so the
  default recipe stays lossless.
- `rawtherapee`: `rawtherapee-cli` with a generated `.pp3` profile, 16-bit TIFF output. Mapping
  is approximate: temperature/tint are applied post-hoc in linear light, positive highlights and
  negative shadows are not mapped (warnings), crop and resize happen after RT. Verified with
  RawTherapee 5.13 on real ARW/CR2 files: rotation sign (edge correlation 0.97/0.91 against the
  LibRaw render), version detection, Lensfun auto (distortion + vignetting applied), ~1 s per
  2048 px preview and ~1.9 s full size. The neutral base profile is used deliberately (no `-d`)
  so output does not depend on local RawTherapee preferences; for RAW sources the adapter adds a
  fixed base look (+0.9 EV, highlight compression 50, contrast +5) tuned on the Sony ARW and
  Canon CR2 bodies so switching engine does not shift brightness (percentiles within ~0.03).
- Edits are rendered only on the PC worker (`render_edit`, `export_edit` jobs). Exports go to
  `FOTOMIND_EXPORT_DIR` and are refused inside a registered storage root (ADR-0007).
- Auto develop (`auto_develop` job, `imaging.auto`) is engine-independent: it analyses a
  2048 px LibRaw decode through the real tone pipeline and outputs an ordinary `DevelopSettings`
  recipe, stored as an `Auto` edit version (originals untouched; photos with edits are skipped).
- Finishing tools (EPIC 6.12, `imaging.finishing.finish`) run after each engine's base render,
  on sRGB-encoded pixels at output size, so whites/blacks, presence, tone curve, HSL, black &
  white, colour grading, noise reduction, sharpening, vignette and grain mean the same on LibRaw
  and RawTherapee (no `.pp3` mapping). Presence radii scale with the image (preview ≈ export);
  sharpening, NR and grain work in output pixels. `DevelopSettings.canonical()` omits these
  fields while at their defaults, so existing recipes keep their render keys and no pipeline
  version bump was needed. Grain uses a fixed seed: same recipe, same pixels.
