import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import {
  ArrowLeft,
  ChevronRight,
  Copy,
  Crosshair,
  Download,
  FlipHorizontal2,
  ImageOff,
  Loader2,
  Plus,
  Redo2,
  RotateCcw,
  RotateCw,
  SplitSquareHorizontal,
  Trash2,
  Undo2,
  Wand2,
} from "lucide-react";
import type {
  AssetDetail,
  AssetSummary,
  DevelopEngine,
  DevelopEngineId,
  DevelopSettings,
  EditExport,
  EditSession,
  FotoMindClient,
  Job,
} from "@fotomind/api-client";
import { isTyping } from "./AssetInspector";
import { CurveEditor } from "./CurveEditor";
import {
  BAND_NAMES,
  BandMixer,
  GradeWheel,
  Slider,
  capitalise,
  type BandName,
  type BandValues,
  type SliderSpec,
} from "./DevelopControls";
import { errorMessage } from "./format";
import {
  MIN_TARGET_SATURATION,
  bandWeights,
  hueOf,
  loadPixels,
  sampleColour,
  toSourcePoint,
} from "./targeted";
import { ZoomableImage, type ImageTool } from "./ZoomableImage";

export interface DevelopViewProps {
  client: FotoMindClient;
  /** The photo being developed, or null to pick one. */
  assetId: string | null;
  onPickAsset(assetId: string): void;
  onBack(): void;
}

export const ORIGINAL_SETTINGS: DevelopSettings = {
  version: 1,
  exposure: 0,
  white_balance: "as_shot",
  temperature: 0,
  tint: 0,
  contrast: 0,
  highlights: 0,
  shadows: 0,
  saturation: 0,
  rotate: 0,
  flip_horizontal: false,
  straighten: 0,
  crop: null,
  lens_correction: false,
  whites: 0,
  blacks: 0,
  vibrance: 0,
  clarity: 0,
  texture: 0,
  dehaze: 0,
  sharpen_amount: 0,
  sharpen_radius: 1,
  sharpen_masking: 0,
  noise_reduction: 0,
  color_noise_reduction: 0,
  hsl: null,
  tone_curve: null,
  monochrome: false,
  bw_mix: null,
  color_grading: null,
  vignette: 0,
  vignette_midpoint: 50,
  grain: 0,
  grain_size: 25,
};

type NumericKey =
  | "exposure"
  | "temperature"
  | "tint"
  | "contrast"
  | "highlights"
  | "shadows"
  | "saturation"
  | "straighten"
  | "whites"
  | "blacks"
  | "vibrance"
  | "clarity"
  | "texture"
  | "dehaze"
  | "sharpen_amount"
  | "sharpen_radius"
  | "sharpen_masking"
  | "noise_reduction"
  | "color_noise_reduction"
  | "vignette"
  | "vignette_midpoint"
  | "grain"
  | "grain_size";

const signed = (value: number) => (value > 0 ? `+${value}` : String(value));
const plain = (value: number) => String(value);
const bipolar = (key: string, label: string, track?: string): SliderSpec => ({
  key,
  label,
  min: -100,
  max: 100,
  step: 1,
  track,
  format: signed,
});
const amount = (key: string, label: string, neutral = 0): SliderSpec => ({
  key,
  label,
  min: 0,
  max: 100,
  step: 1,
  neutral,
  format: plain,
});

/** Track backgrounds that show what a slider does (left = minimum). */
const TRACKS = {
  light: "linear-gradient(90deg, #121212, #ececec)",
  temperature: "linear-gradient(90deg, #3d7be0, #c9ccd1, #f0b53c)",
  tint: "linear-gradient(90deg, #3fae5a, #c9ccd1, #d64fb0)",
  saturation: "linear-gradient(90deg, #8a8a8a, #d9534f, #e8c547, #4caf50, #3d7be0, #9b59b6)",
  haze: "linear-gradient(90deg, #dfe3e8, #33445a)",
  balance: "linear-gradient(90deg, #2b3a55, #c9ccd1, #f3e6c8)",
};

type Bands = NonNullable<DevelopSettings["bw_mix"]>;
type Hsl = NonNullable<DevelopSettings["hsl"]>;
type ColorGrading = NonNullable<DevelopSettings["color_grading"]>;
type GradeZoneName = "shadows" | "midtones" | "highlights";
type TargetMode = "bw" | "hsl";
const NEUTRAL_BANDS = Object.fromEntries(BAND_NAMES.map((b) => [b, 0])) as BandValues;
const bandsOf = (bands: Bands | null | undefined): BandValues => ({ ...NEUTRAL_BANDS, ...bands });
const isNeutralBands = (bands: Bands) => BAND_NAMES.every((b) => !bands[b]);
const clampBand = (v: number) => Math.round(Math.min(100, Math.max(-100, v)));

/** Classic black & white filter looks (per-band mix). */
const BW_PRESETS: { label: string; mix: Partial<BandValues> }[] = [
  { label: "Neutral", mix: {} },
  {
    label: "Red filter",
    mix: { red: 40, orange: 30, yellow: 10, green: -20, aqua: -30, blue: -50, magenta: 20 },
  },
  {
    label: "Orange filter",
    mix: { red: 25, orange: 40, yellow: 25, green: -10, aqua: -25, blue: -40 },
  },
  { label: "Yellow filter", mix: { red: 10, orange: 20, yellow: 35, aqua: -15, blue: -25 } },
  {
    label: "Green filter",
    mix: { red: -30, orange: -15, yellow: 20, green: 40, aqua: 10, magenta: -20 },
  },
  {
    label: "Blue filter",
    mix: { red: -30, orange: -30, yellow: -20, aqua: 30, blue: 40, purple: 20 },
  },
];

const SLIDERS: Record<NumericKey, SliderSpec> = {
  whites: bipolar("whites", "Whites", TRACKS.light),
  blacks: bipolar("blacks", "Blacks", TRACKS.light),
  vibrance: bipolar("vibrance", "Vibrance", TRACKS.saturation),
  clarity: bipolar("clarity", "Clarity"),
  texture: bipolar("texture", "Texture"),
  dehaze: bipolar("dehaze", "Dehaze", TRACKS.haze),
  sharpen_amount: amount("sharpen_amount", "Sharpening"),
  sharpen_radius: {
    key: "sharpen_radius",
    label: "Radius",
    min: 0.5,
    max: 3,
    step: 0.1,
    neutral: 1,
    format: (v) => `${v.toFixed(1)} px`,
  },
  sharpen_masking: amount("sharpen_masking", "Masking"),
  noise_reduction: amount("noise_reduction", "Luminance noise"),
  color_noise_reduction: amount("color_noise_reduction", "Colour noise"),
  vignette: bipolar("vignette", "Vignette", TRACKS.light),
  vignette_midpoint: amount("vignette_midpoint", "Midpoint", 50),
  grain: amount("grain", "Grain"),
  grain_size: amount("grain_size", "Grain size", 25),
  exposure: {
    key: "exposure",
    label: "Exposure",
    track: TRACKS.light,
    min: -5,
    max: 5,
    step: 0.05,
    format: (v) => `${signed(Number(v.toFixed(2)))} EV`,
  },
  temperature: {
    key: "temperature",
    label: "Temperature",
    track: TRACKS.temperature,
    min: -100,
    max: 100,
    step: 1,
    format: signed,
  },
  tint: {
    key: "tint",
    label: "Tint",
    track: TRACKS.tint,
    min: -100,
    max: 100,
    step: 1,
    format: signed,
  },
  contrast: { key: "contrast", label: "Contrast", min: -100, max: 100, step: 1, format: signed },
  highlights: {
    key: "highlights",
    label: "Highlights",
    track: TRACKS.light,
    min: -100,
    max: 100,
    step: 1,
    format: signed,
  },
  shadows: {
    key: "shadows",
    label: "Shadows",
    track: TRACKS.light,
    min: -100,
    max: 100,
    step: 1,
    format: signed,
  },
  saturation: {
    key: "saturation",
    label: "Saturation",
    track: TRACKS.saturation,
    min: -100,
    max: 100,
    step: 1,
    format: signed,
  },
  straighten: {
    key: "straighten",
    label: "Straighten",
    min: -45,
    max: 45,
    step: 0.1,
    format: (v) => `${signed(Number(v.toFixed(1)))}°`,
  },
};

type SettingKey = keyof DevelopSettings;
const SECTION_FIELDS = {
  "White balance": ["white_balance", "temperature", "tint"],
  "Exposure & tone": ["exposure", "contrast", "highlights", "shadows", "whites", "blacks"],
  Presence: ["clarity", "texture", "dehaze"],
  "Tone curve": ["tone_curve"],
  Colour: ["saturation", "vibrance"],
  "Colour mixer (HSL)": ["hsl"],
  "Black & white": ["monochrome", "bw_mix"],
  "Colour grading": ["color_grading"],
  Detail: [
    "sharpen_amount",
    "sharpen_radius",
    "sharpen_masking",
    "noise_reduction",
    "color_noise_reduction",
  ],
  Effects: ["vignette", "vignette_midpoint", "grain", "grain_size"],
  "Crop & rotate": ["rotate", "flip_horizontal", "straighten", "crop"],
  Lens: ["lens_correction"],
} satisfies Record<string, SettingKey[]>;
type SectionTitle = keyof typeof SECTION_FIELDS;

const COMMIT_DELAY_MS = 400;
const POLL_MS = 600;
const POLL_LIMIT = 400;
const EXPORT_SIZES: { label: string; value: number | null }[] = [
  { label: "Full size", value: null },
  { label: "4096 px", value: 4096 },
  { label: "2048 px", value: 2048 },
  { label: "1024 px", value: 1024 },
];

const sleep = (ms: number) => new Promise((resolve) => window.setTimeout(resolve, ms));
/** Fills fields the server left out (recipes saved before a tool existed) with defaults. */
const complete = (s: DevelopSettings): DevelopSettings => ({ ...ORIGINAL_SETTINGS, ...s });
const stableJson = (value: unknown) =>
  JSON.stringify(value, (_key, v: unknown) =>
    v && typeof v === "object" && !Array.isArray(v)
      ? Object.fromEntries(Object.entries(v).sort(([a], [b]) => a.localeCompare(b)))
      : v,
  );
const sameSettings = (a: DevelopSettings, b: DevelopSettings) =>
  stableJson(complete(a)) === stableJson(complete(b));
const fileName = (path: string) => path.split(/[\\/]/).pop() ?? path;

/** Crop as margins in percent, which maps onto simple inset sliders. */
type Margins = { left: number; top: number; right: number; bottom: number };

function marginsOf(settings: DevelopSettings): Margins {
  const c = settings.crop;
  if (!c) return { left: 0, top: 0, right: 0, bottom: 0 };
  const pct = (v: number) => Math.round(v * 1000) / 10;
  return { left: pct(c.left), top: pct(c.top), right: pct(1 - c.right), bottom: pct(1 - c.bottom) };
}

function cropOf(m: Margins): DevelopSettings["crop"] {
  if (!m.left && !m.top && !m.right && !m.bottom) return null;
  return {
    left: m.left / 100,
    top: m.top / 100,
    right: 1 - m.right / 100,
    bottom: 1 - m.bottom / 100,
  };
}

async function waitForJob(
  client: FotoMindClient,
  job: Job,
  alive: () => boolean,
): Promise<Job | null> {
  let current = job;
  for (let i = 0; i < POLL_LIMIT && alive(); i++) {
    if (!["queued", "running"].includes(current.status)) return current;
    await sleep(POLL_MS);
    current = await client.getJob(job.id);
  }
  return alive() ? current : null;
}

function Section({
  title,
  changed,
  onReset,
  collapsible = false,
  children,
}: {
  title: string;
  changed: boolean;
  onReset(): void;
  /** Starts folded unless it has changes. */
  collapsible?: boolean;
  children: ReactNode;
}) {
  const [open, setOpen] = useState(!collapsible || changed);
  return (
    <section className="fm-panel-section fm-dev-section" aria-label={title}>
      <div className="fm-panel-head">
        {collapsible ? (
          <h3>
            <button
              type="button"
              className="fm-dev-fold"
              aria-expanded={open}
              onClick={() => setOpen(!open)}
            >
              <ChevronRight aria-hidden="true" className={open ? "fm-dev-fold-open" : ""} />
              {title}
              {changed && <span className="fm-dev-dot" aria-label="(changed)" />}
            </button>
          </h3>
        ) : (
          <h3>{title}</h3>
        )}
        <button
          type="button"
          className="fm-btn fm-btn-ghost fm-btn-sm"
          disabled={!changed}
          onClick={onReset}
          title={`Reset ${title.toLowerCase()}`}
        >
          Reset
        </button>
      </div>
      {open && children}
    </section>
  );
}

function AssetPicker({ client, onPick }: { client: FotoMindClient; onPick(id: string): void }) {
  const [items, setItems] = useState<AssetSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let cancelled = false;
    client
      .listAssets({ asset_type: "photo", limit: 48, availability: "online" })
      .then((page) => !cancelled && setItems(page.items))
      .catch((err: unknown) => !cancelled && setError(errorMessage(err)));
    return () => {
      cancelled = true;
    };
  }, [client]);
  return (
    <div className="fm-page">
      <div className="fm-page-head">
        <h2>Develop</h2>
      </div>
      <p className="fm-notice">
        Pick a photo to develop. Edits are saved as versions; originals are never modified.
      </p>
      {error && (
        <p role="alert" className="fm-error">
          {error}
        </p>
      )}
      {items?.length === 0 && <p className="fm-muted">No online photos yet.</p>}
      <ul className="fm-dev-picker">
        {items?.map((a) => (
          <li key={a.id}>
            <button type="button" onClick={() => onPick(a.id)} title={a.display_name}>
              {(a.edit_thumbnail_url ?? a.thumbnail_url) ? (
                <img
                  src={client.url((a.edit_thumbnail_url ?? a.thumbnail_url)!)}
                  alt={a.display_name}
                  loading="lazy"
                />
              ) : (
                <span className="fm-tile-placeholder">{a.display_name}</span>
              )}
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

export function DevelopView({ client, assetId, onPickAsset, onBack }: DevelopViewProps) {
  if (assetId === null) return <AssetPicker client={client} onPick={onPickAsset} />;
  return <DevelopEditor key={assetId} client={client} assetId={assetId} onBack={onBack} />;
}

function DevelopEditor({
  client,
  assetId,
  onBack,
}: {
  client: FotoMindClient;
  assetId: string;
  onBack(): void;
}) {
  const [asset, setAsset] = useState<AssetDetail | null>(null);
  const [sessions, setSessions] = useState<EditSession[]>([]);
  const [session, setSession] = useState<EditSession | null>(null);
  const [draft, setDraft] = useState<DevelopSettings>(ORIGINAL_SETTINGS);
  const [engines, setEngines] = useState<DevelopEngine[]>([]);
  const [exports, setExports] = useState<EditExport[]>([]);
  const [showOriginal, setShowOriginal] = useState(false);
  const [rendering, setRendering] = useState<string | null>(null);
  const [warnings, setWarnings] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [exportFormat, setExportFormat] = useState<"jpeg" | "tiff">("jpeg");
  const [bitDepth, setBitDepth] = useState<8 | 16>(16);
  const [quality, setQuality] = useState(92);
  const [exportSize, setExportSize] = useState<number | null>(null);
  const [exporting, setExporting] = useState<string | null>(null);
  const [hslPart, setHslPart] = useState<keyof Hsl>("saturation");
  const [target, setTarget] = useState<TargetMode | null>(null);
  const [targetHint, setTargetHint] = useState<string | null>(null);
  const targetPixels = useRef<{ url: string; data: ImageData | null } | null>(null);
  const targetDrag = useRef<{
    weights: Partial<Record<BandName, number>>;
    start: BandValues;
  } | null>(null);

  const sessionRef = useRef<EditSession | null>(null);
  const draftRef = useRef(draft);
  const commitTimer = useRef<number | undefined>(undefined);
  const editCounter = useRef(0);
  const previewToken = useRef(0);
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      window.clearTimeout(commitTimer.current);
    };
  }, []);

  const adopt = useCallback((s: EditSession, syncDraft = true) => {
    sessionRef.current = s;
    setSession(s);
    setSessions((list) =>
      list.some((x) => x.id === s.id) ? list.map((x) => (x.id === s.id ? s : x)) : [...list, s],
    );
    if (syncDraft) {
      draftRef.current = complete(s.settings);
      setDraft(draftRef.current);
    }
  }, []);

  const refreshPreview = useCallback(
    async (s: EditSession) => {
      const token = ++previewToken.current;
      const alive = () => mounted.current && token === previewToken.current;
      try {
        const queued = await client.requestEditPreview(s.id);
        if (!alive()) return;
        if (!queued.job) {
          setRendering(null);
          return;
        }
        setRendering("Rendering on the PC…");
        const done = await waitForJob(client, queued.job, alive);
        if (!done || !alive()) return;
        if (done.status === "succeeded") {
          const fresh = await client.getEditSession(s.id);
          if (!alive()) return;
          adopt(fresh, false);
          setWarnings(((done.result as { warnings?: string[] }).warnings ?? []).slice(0, 3));
          setRendering(null);
        } else if (done.status === "failed") {
          setRendering(null);
          setError(`Preview failed: ${done.error ?? "unknown error"}`);
        } else if (done.status !== "cancelled") {
          setRendering("Waiting for the PC worker… (is fotomind-worker run active?)");
        }
      } catch (err) {
        if (alive()) {
          setRendering(null);
          setError(errorMessage(err));
        }
      }
    },
    [client, adopt],
  );

  useEffect(() => {
    let cancelled = false;
    Promise.all([
      client.getAsset(assetId),
      client.listEditSessions(assetId),
      client.developEngines(),
    ])
      .then(([a, list, engineList]) => {
        if (cancelled) return;
        setAsset(a);
        setEngines(engineList);
        setSessions(list);
        const latest = [...list].sort((x, y) => y.updated_at.localeCompare(x.updated_at))[0];
        if (latest) {
          adopt(latest);
          void refreshPreview(latest);
        }
      })
      .catch((err: unknown) => !cancelled && setError(errorMessage(err)));
    client
      .listExports({ asset_id: assetId })
      .then((list) => !cancelled && setExports(list))
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [client, assetId, adopt, refreshPreview]);

  const ensureSession = useCallback(async (): Promise<EditSession> => {
    if (sessionRef.current) return sessionRef.current;
    const created = await client.createEditSession(assetId);
    adopt(created, false);
    return created;
  }, [client, assetId, adopt]);

  const commitNow = useCallback(async () => {
    window.clearTimeout(commitTimer.current);
    const settings = draftRef.current;
    const counter = editCounter.current;
    try {
      const s = await ensureSession();
      if (sameSettings(s.settings, settings)) return s;
      const updated = await client.addEditStep(s.id, settings);
      if (!mounted.current) return updated;
      // Keep slider positions the user moved while the request was in flight.
      adopt(updated, counter === editCounter.current);
      void refreshPreview(updated);
      return updated;
    } catch (err) {
      setError(errorMessage(err));
      return null;
    }
  }, [client, adopt, ensureSession, refreshPreview]);

  const change = useCallback(
    (patch: Partial<DevelopSettings>) => {
      const next = { ...draftRef.current, ...patch };
      draftRef.current = next;
      editCounter.current += 1;
      setDraft(next);
      setError(null);
      window.clearTimeout(commitTimer.current);
      commitTimer.current = window.setTimeout(() => void commitNow(), COMMIT_DELAY_MS);
    },
    [commitNow],
  );

  const historyAction = useCallback(
    async (action: (id: string) => Promise<EditSession>) => {
      window.clearTimeout(commitTimer.current);
      const s = sessionRef.current;
      if (!s) return;
      try {
        const updated = await action(s.id);
        adopt(updated);
        void refreshPreview(updated);
      } catch (err) {
        setError(errorMessage(err));
      }
    },
    [adopt, refreshPreview],
  );

  const [analysing, setAnalysing] = useState(false);
  const autoDevelop = useCallback(async () => {
    window.clearTimeout(commitTimer.current);
    setAnalysing(true);
    setError(null);
    const alive = () => mounted.current;
    try {
      const { job } = await client.autoSettings(assetId);
      const done = await waitForJob(client, job, alive);
      if (!done || !alive()) return;
      if (done.status !== "succeeded") {
        setError(
          done.status === "failed"
            ? `Auto failed: ${done.error ?? "unknown error"}`
            : "Auto is waiting for the PC worker? (is fotomind-worker run active?)",
        );
        return;
      }
      const auto = (done.result as { settings?: Partial<DevelopSettings> }).settings ?? {};
      const next = { ...draftRef.current, ...auto };
      draftRef.current = next;
      editCounter.current += 1;
      setDraft(next);
      const s = await ensureSession();
      const updated = await client.addEditStep(s.id, next, "Auto");
      if (!alive()) return;
      adopt(updated);
      void refreshPreview(updated);
    } catch (err) {
      if (alive()) setError(errorMessage(err));
    } finally {
      if (alive()) setAnalysing(false);
    }
  }, [client, assetId, adopt, ensureSession, refreshPreview]);

  const undo = useCallback(() => historyAction(client.undoEdit), [client, historyAction]);
  const redo = useCallback(() => historyAction(client.redoEdit), [client, historyAction]);

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (isTyping(event.target)) return;
      const mod = event.ctrlKey || event.metaKey;
      const key = event.key.toLowerCase();
      if (mod && key === "z" && !event.shiftKey) {
        event.preventDefault();
        void undo();
      } else if (mod && (key === "y" || (key === "z" && event.shiftKey))) {
        event.preventDefault();
        void redo();
      } else if (key === "\\") {
        setShowOriginal((v) => !v);
      } else if (key === "escape") {
        setTarget(null);
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [undo, redo]);

  // The targeted tool samples colours from the original preview (what the bands key on).
  const targetSource = target && asset?.preview_url ? client.url(asset.preview_url) : null;
  useEffect(() => {
    if (!targetSource || targetPixels.current?.url === targetSource) return;
    const entry: { url: string; data: ImageData | null } = { url: targetSource, data: null };
    targetPixels.current = entry;
    void loadPixels(targetSource).then((data) => {
      entry.data = data;
    });
  }, [targetSource]);

  async function switchTo(id: string) {
    window.clearTimeout(commitTimer.current);
    const target = sessions.find((s) => s.id === id);
    if (!target) return;
    adopt(target);
    void refreshPreview(target);
  }

  async function newVersion(duplicate: boolean) {
    try {
      await commitNow();
      const created = await client.createEditSession(
        assetId,
        duplicate && sessionRef.current ? { from_session_id: sessionRef.current.id } : {},
      );
      adopt(created);
      void refreshPreview(created);
    } catch (err) {
      setError(errorMessage(err));
    }
  }

  async function deleteVersion() {
    const s = sessionRef.current;
    if (!s || !window.confirm(`Delete "${s.name}" and its history? Exported files are kept.`))
      return;
    try {
      await client.deleteEditSession(s.id);
      const rest = sessions.filter((x) => x.id !== s.id);
      setSessions(rest);
      sessionRef.current = null;
      setSession(null);
      const next = rest[rest.length - 1];
      if (next) {
        adopt(next);
        void refreshPreview(next);
      } else {
        draftRef.current = ORIGINAL_SETTINGS;
        setDraft(ORIGINAL_SETTINGS);
      }
    } catch (err) {
      setError(errorMessage(err));
    }
  }

  async function changeEngine(engine: DevelopEngineId) {
    try {
      const s = await ensureSession();
      const updated = await client.updateEditSession(s.id, { engine });
      adopt(updated, false);
      void refreshPreview(updated);
    } catch (err) {
      setError(errorMessage(err));
    }
  }

  async function startExport() {
    setError(null);
    const s = await commitNow();
    if (!s) return;
    try {
      const job = await client.createExport({
        session_id: s.id,
        format: exportFormat,
        bit_depth: exportFormat === "jpeg" ? 8 : bitDepth,
        quality,
        max_px: exportSize,
      });
      setExporting("Exporting on the PC…");
      const done = await waitForJob(client, job, () => mounted.current);
      if (!mounted.current || !done) return;
      setExporting(null);
      if (done.status === "succeeded") {
        setExports(await client.listExports({ asset_id: assetId }));
      } else if (done.status === "failed") {
        setError(`Export failed: ${done.error ?? "unknown error"}`);
      }
    } catch (err) {
      setExporting(null);
      setError(errorMessage(err));
    }
  }

  const changed = (keys: SettingKey[]) =>
    keys.some((k) => stableJson(draft[k] ?? null) !== stableJson(ORIGINAL_SETTINGS[k] ?? null));
  const sectionProps = (title: SectionTitle) => {
    const keys: SettingKey[] = SECTION_FIELDS[title];
    return {
      title,
      changed: changed(keys),
      onReset: () =>
        change(
          Object.fromEntries(
            keys.map((k) => [k, ORIGINAL_SETTINGS[k]]),
          ) as Partial<DevelopSettings>,
        ),
    };
  };
  const slider = (key: NumericKey) => (
    <Slider
      spec={SLIDERS[key]}
      value={draft[key] ?? SLIDERS[key].neutral ?? 0}
      onChange={(v) => change({ [key]: v })}
    />
  );
  const hsl: Record<keyof Hsl, BandValues> = {
    hue: bandsOf(draft.hsl?.hue),
    saturation: bandsOf(draft.hsl?.saturation),
    luminance: bandsOf(draft.hsl?.luminance),
  };
  const changeHsl = (part: keyof Hsl, bands: BandValues) => {
    const next = { ...hsl, [part]: bands };
    const neutral = (["hue", "saturation", "luminance"] as const).every((p) =>
      isNeutralBands(next[p]),
    );
    change({ hsl: neutral ? null : next });
  };
  const grading = {
    shadows: { hue: 0, saturation: 0, ...draft.color_grading?.shadows },
    midtones: { hue: 0, saturation: 0, ...draft.color_grading?.midtones },
    highlights: { hue: 0, saturation: 0, ...draft.color_grading?.highlights },
    balance: draft.color_grading?.balance ?? 0,
  };
  const changeGrading = (patch: Partial<ColorGrading>) => {
    const next = { ...grading, ...patch };
    const neutral =
      !next.balance &&
      (["shadows", "midtones", "highlights"] as const).every((z) => !next[z].saturation);
    change({ color_grading: neutral ? null : next });
  };
  const applyTarget = (mode: TargetMode, bands: BandValues) =>
    mode === "bw"
      ? change({ bw_mix: isNeutralBands(bands) ? null : bands })
      : changeHsl(hslPart, bands);
  const activeTarget = target === "bw" && !draft.monochrome ? null : target;
  const tool: ImageTool | null =
    activeTarget && !showOriginal
      ? {
          start: (u, v) => {
            const data = targetPixels.current?.data;
            if (!data) {
              setTargetHint("Still loading the photo's colours?");
              return false;
            }
            const [su, sv] = toSourcePoint(u, v, draftRef.current, data.width / data.height);
            const rgb = sampleColour(data, su, sv);
            if (!rgb) return false;
            const { hue, saturation } = hueOf(...rgb);
            if (saturation < MIN_TARGET_SATURATION) {
              setTargetHint("No colour there to adjust; try a more colourful spot.");
              return false;
            }
            const weights = bandWeights(hue);
            const s = draftRef.current;
            targetDrag.current = {
              weights,
              start: activeTarget === "bw" ? bandsOf(s.bw_mix) : bandsOf(s.hsl?.[hslPart]),
            };
            const names = Object.entries(weights)
              .filter(([, w]) => w > 0.15)
              .map(([b]) => b);
            setTargetHint(`Adjusting ${names.join(" + ")} ? drag up or down`);
            return true;
          },
          drag: (_dx, dy) => {
            const d = targetDrag.current;
            if (!d) return;
            const next = { ...d.start };
            for (const [band, w] of Object.entries(d.weights) as [BandName, number][]) {
              next[band] = clampBand(d.start[band] - dy * 0.5 * w);
            }
            applyTarget(activeTarget, next);
          },
          end: () => {
            targetDrag.current = null;
          },
        }
      : null;
  const targetButton = (mode: TargetMode) => (
    <div className="fm-dev-target">
      <button
        type="button"
        className={`fm-btn fm-btn-ghost fm-btn-sm${target === mode ? " fm-btn-active" : ""}`}
        aria-pressed={target === mode}
        title="Drag up or down on the photo to adjust the colour under the cursor (Esc to stop)"
        onClick={() => {
          setTarget(target === mode ? null : mode);
          setTargetHint(null);
        }}
      >
        <Crosshair aria-hidden="true" />
        Target on photo
      </button>
      {target === mode && (
        <span className="fm-small fm-muted">
          {targetHint ?? "Drag up or down on the photo over a colour."}
        </span>
      )}
    </div>
  );
  const margins = marginsOf(draft);
  const engine = engines.find((e) => e.id === (session?.engine ?? "libraw"));
  const before = asset?.preview_url ?? asset?.thumbnail_url ?? null;
  const shown = showOriginal ? before : (session?.preview_url ?? before);
  const pending = !showOriginal && session !== null && !session.preview_current;
  const hasRaw = asset?.files.some((f) => f.role === "raw_original") ?? false;

  return (
    <div className="fm-develop">
      <div className="fm-dev-stage">
        <div className="fm-libbar fm-dev-bar">
          <button type="button" className="fm-btn fm-btn-ghost" onClick={onBack}>
            <ArrowLeft aria-hidden="true" />
            Library
          </button>
          <div className="fm-libbar-title">
            <h2>{asset?.display_name ?? "Develop"}</h2>
            {hasRaw && <span className="fm-pill fm-pill-accent">RAW</span>}
          </div>
          <div className="fm-libbar-tools">
            <button
              type="button"
              className="fm-icon-btn"
              aria-label="Undo"
              title="Undo (Ctrl+Z)"
              disabled={!session?.can_undo}
              onClick={() => void undo()}
            >
              <Undo2 aria-hidden="true" />
            </button>
            <button
              type="button"
              className="fm-icon-btn"
              aria-label="Redo"
              title="Redo (Ctrl+Y)"
              disabled={!session?.can_redo}
              onClick={() => void redo()}
            >
              <Redo2 aria-hidden="true" />
            </button>
            <button
              type="button"
              className={`fm-btn${showOriginal ? " fm-btn-active" : ""}`}
              aria-pressed={showOriginal}
              title="Compare with the original (\)"
              onClick={() => setShowOriginal((v) => !v)}
            >
              <SplitSquareHorizontal aria-hidden="true" />
              {showOriginal ? "Original" : "Edited"}
            </button>
          </div>
        </div>

        {shown ? (
          <ZoomableImage
            className="fm-dev-canvas"
            tool={tool}
            src={client.url(shown)}
            alt={showOriginal ? `${asset?.display_name} (original)` : (asset?.display_name ?? "")}
            imgClassName={pending ? "fm-dev-stale" : undefined}
            resetKey={assetId}
            busy={pending || rendering !== null}
          >
            {(rendering || pending) && !showOriginal && (
              <span className="fm-dev-status" role="status">
                <Loader2 aria-hidden="true" className="fm-spin" />
                {rendering ?? "Updating preview…"}
              </span>
            )}
          </ZoomableImage>
        ) : (
          <div className="fm-dev-canvas">
            <div className="fm-tile-placeholder">
              <ImageOff aria-hidden="true" /> No preview yet
            </div>
          </div>
        )}
        {error && (
          <p role="alert" className="fm-error fm-dev-error">
            {error}
          </p>
        )}
      </div>

      <aside className="fm-inspector fm-dev-inspector" aria-label="Develop controls">
        <div className="fm-inspector-body">
          <section className="fm-dev-section" aria-label="Version">
            <div className="fm-dev-row">
              <select
                className="fm-select"
                aria-label="Version"
                value={session?.id ?? ""}
                onChange={(e) => void switchTo(e.target.value)}
              >
                {!session && <option value="">Original (no edits yet)</option>}
                {sessions.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.name}
                  </option>
                ))}
              </select>
              <button
                type="button"
                className="fm-icon-btn"
                aria-label="New version"
                title="New version from the original"
                onClick={() => void newVersion(false)}
              >
                <Plus aria-hidden="true" />
              </button>
              <button
                type="button"
                className="fm-icon-btn"
                aria-label="Duplicate version"
                title="Duplicate this version"
                disabled={!session}
                onClick={() => void newVersion(true)}
              >
                <Copy aria-hidden="true" />
              </button>
              <button
                type="button"
                className="fm-icon-btn"
                aria-label="Delete version"
                title="Delete this version"
                disabled={!session}
                onClick={() => void deleteVersion()}
              >
                <Trash2 aria-hidden="true" />
              </button>
            </div>
            <label className="fm-dev-field">
              <span>Engine</span>
              <select
                className="fm-select"
                value={session?.engine ?? "libraw"}
                onChange={(e) => void changeEngine(e.target.value as DevelopEngineId)}
              >
                {engines.map((e) => (
                  <option key={e.id} value={e.id} title={e.description}>
                    {e.label}
                  </option>
                ))}
              </select>
            </label>
            {session?.preview_engine_version && (
              <p className="fm-small fm-muted">{session.preview_engine_version}</p>
            )}
            <button
              type="button"
              className="fm-btn fm-btn-primary"
              disabled={analysing}
              title="Analyse this photo and set white balance, exposure, tone, vibrance and detail (keeps crop, curves, B&W and effects; undoable)"
              onClick={() => void autoDevelop()}
            >
              <Wand2 aria-hidden="true" />
              {analysing ? "Analysing on the PC?" : "Auto"}
            </button>
          </section>

          <Section {...sectionProps("White balance")}>
            <div className="fm-segmented" role="radiogroup" aria-label="White balance mode">
              {(["as_shot", "auto"] as const).map((mode) => (
                <label key={mode}>
                  <input
                    type="radio"
                    name="fm-dev-wb"
                    checked={draft.white_balance === mode}
                    onChange={() => change({ white_balance: mode })}
                  />
                  {mode === "as_shot" ? "As shot" : "Auto WB"}
                </label>
              ))}
            </div>
            {slider("temperature")}
            {slider("tint")}
          </Section>

          <Section {...sectionProps("Exposure & tone")}>
            {slider("exposure")}
            {slider("contrast")}
            {slider("highlights")}
            {slider("shadows")}
            {slider("whites")}
            {slider("blacks")}
          </Section>

          <Section {...sectionProps("Presence")}>
            {slider("clarity")}
            {slider("texture")}
            {slider("dehaze")}
          </Section>

          <Section {...sectionProps("Tone curve")} collapsible>
            <CurveEditor value={draft.tone_curve} onChange={(c) => change({ tone_curve: c })} />
          </Section>

          <Section {...sectionProps("Colour")}>
            {slider("vibrance")}
            {slider("saturation")}
          </Section>

          <Section {...sectionProps("Colour mixer (HSL)")} collapsible>
            <div className="fm-segmented" role="radiogroup" aria-label="Colour mixer adjustment">
              {(["hue", "saturation", "luminance"] as const).map((part) => (
                <label key={part}>
                  <input
                    type="radio"
                    name="fm-dev-hsl"
                    checked={hslPart === part}
                    onChange={() => setHslPart(part)}
                  />
                  {capitalise(part)}
                </label>
              ))}
            </div>
            {targetButton("hsl")}
            <BandMixer
              label={`${capitalise(hslPart)} by colour`}
              mode={hslPart}
              values={hsl[hslPart]}
              onChange={(b) => changeHsl(hslPart, b)}
            />
          </Section>

          <Section {...sectionProps("Black & white")} collapsible>
            <label className="fm-edit-checks">
              <span>
                <input
                  type="checkbox"
                  checked={draft.monochrome ?? false}
                  onChange={(e) => change({ monochrome: e.target.checked })}
                />{" "}
                Convert to black &amp; white
              </span>
            </label>
            {draft.monochrome && (
              <>
                <div className="fm-chips" role="group" aria-label="Black and white filter">
                  {BW_PRESETS.map((p) => {
                    const mix = { ...NEUTRAL_BANDS, ...p.mix };
                    const on = stableJson(mix) === stableJson(bandsOf(draft.bw_mix));
                    return (
                      <button
                        key={p.label}
                        type="button"
                        className={`fm-chip${on ? " fm-chip-active" : ""}`}
                        aria-pressed={on}
                        onClick={() => change({ bw_mix: isNeutralBands(mix) ? null : mix })}
                      >
                        {p.label}
                      </button>
                    );
                  })}
                </div>
                {targetButton("bw")}
                <BandMixer
                  label="Black & white mix"
                  mode="bw"
                  values={bandsOf(draft.bw_mix)}
                  onChange={(mix) => change({ bw_mix: isNeutralBands(mix) ? null : mix })}
                />
              </>
            )}
          </Section>

          <Section {...sectionProps("Colour grading")} collapsible>
            <div className="fm-wheels">
              {(["shadows", "midtones", "highlights"] as GradeZoneName[]).map((zone) => (
                <GradeWheel
                  key={zone}
                  label={capitalise(zone)}
                  value={grading[zone]}
                  onChange={(z) => changeGrading({ [zone]: z })}
                />
              ))}
            </div>
            <Slider
              spec={bipolar("grade-balance", "Balance", TRACKS.balance)}
              value={grading.balance}
              onChange={(v) => changeGrading({ balance: v })}
            />
          </Section>

          <Section {...sectionProps("Detail")} collapsible>
            {slider("sharpen_amount")}
            {slider("sharpen_radius")}
            {slider("sharpen_masking")}
            {slider("noise_reduction")}
            {slider("color_noise_reduction")}
          </Section>

          <Section {...sectionProps("Effects")} collapsible>
            {slider("vignette")}
            {slider("vignette_midpoint")}
            {slider("grain")}
            {slider("grain_size")}
          </Section>

          <Section {...sectionProps("Crop & rotate")}>
            <div className="fm-dev-row">
              <button
                type="button"
                className="fm-icon-btn"
                aria-label="Rotate left"
                title="Rotate 90° left"
                onClick={() =>
                  change({ rotate: ((draft.rotate + 270) % 360) as DevelopSettings["rotate"] })
                }
              >
                <RotateCcw aria-hidden="true" />
              </button>
              <button
                type="button"
                className="fm-icon-btn"
                aria-label="Rotate right"
                title="Rotate 90° right"
                onClick={() =>
                  change({ rotate: ((draft.rotate + 90) % 360) as DevelopSettings["rotate"] })
                }
              >
                <RotateCw aria-hidden="true" />
              </button>
              <button
                type="button"
                className={`fm-icon-btn${draft.flip_horizontal ? " fm-btn-active" : ""}`}
                aria-label="Flip horizontally"
                aria-pressed={draft.flip_horizontal}
                title="Flip horizontally"
                onClick={() => change({ flip_horizontal: !draft.flip_horizontal })}
              >
                <FlipHorizontal2 aria-hidden="true" />
              </button>
              <span className="fm-small fm-muted fm-num">{draft.rotate}°</span>
            </div>
            {slider("straighten")}
            <div className="fm-dev-crop">
              {(["left", "right", "top", "bottom"] as const).map((side) => (
                <label key={side} className="fm-dev-field">
                  <span>Crop {side}</span>
                  <input
                    type="range"
                    min={0}
                    max={45}
                    step={0.5}
                    value={margins[side]}
                    aria-valuetext={`${margins[side]}%`}
                    onChange={(e) =>
                      change({ crop: cropOf({ ...margins, [side]: Number(e.target.value) }) })
                    }
                  />
                  <span className="fm-num fm-small">{margins[side]}%</span>
                </label>
              ))}
            </div>
          </Section>

          <Section {...sectionProps("Lens")}>
            <label className="fm-edit-checks">
              <span>
                <input
                  type="checkbox"
                  checked={draft.lens_correction}
                  onChange={(e) => change({ lens_correction: e.target.checked })}
                />{" "}
                Lens profile correction
              </span>
            </label>
            {engine && !engine.lens_correction && draft.lens_correction && (
              <p className="fm-small fm-muted">
                {engine.label} cannot apply lens profiles yet; switch to RawTherapee or wait for
                lens profile support.
              </p>
            )}
            {warnings.map((w) => (
              <p key={w} className="fm-small fm-muted">
                {w}
              </p>
            ))}
          </Section>

          <section className="fm-panel-section fm-dev-section" aria-label="History">
            <h3>History</h3>
            <ol className="fm-dev-history">
              {[{ seq: 0, label: "Original" }, ...(session?.steps ?? [])].map((step) => (
                <li key={step.seq}>
                  <button
                    type="button"
                    aria-current={(session?.head_seq ?? 0) === step.seq ? "step" : undefined}
                    className={(session?.head_seq ?? 0) < step.seq ? "fm-dev-redo" : undefined}
                    disabled={!session}
                    onClick={() => void historyAction((id) => client.setEditHead(id, step.seq))}
                  >
                    {step.label}
                  </button>
                </li>
              ))}
            </ol>
            <button
              type="button"
              className="fm-btn"
              disabled={!session || sameSettings(draft, ORIGINAL_SETTINGS)}
              onClick={() => void historyAction(client.resetEdit)}
            >
              <RotateCcw aria-hidden="true" />
              Reset all
            </button>
          </section>

          <section className="fm-panel-section fm-dev-section" aria-label="Export">
            <h3>Export</h3>
            <div className="fm-segmented" role="radiogroup" aria-label="Export format">
              {(["jpeg", "tiff"] as const).map((f) => (
                <label key={f}>
                  <input
                    type="radio"
                    name="fm-dev-format"
                    checked={exportFormat === f}
                    onChange={() => setExportFormat(f)}
                  />
                  {f.toUpperCase()}
                </label>
              ))}
            </div>
            {exportFormat === "jpeg" ? (
              <label className="fm-dev-field">
                <span>Quality</span>
                <input
                  type="range"
                  min={50}
                  max={100}
                  value={quality}
                  onChange={(e) => setQuality(Number(e.target.value))}
                />
                <span className="fm-num fm-small">{quality}</span>
              </label>
            ) : (
              <label className="fm-dev-field">
                <span>Bit depth</span>
                <select
                  className="fm-select"
                  value={bitDepth}
                  onChange={(e) => setBitDepth(Number(e.target.value) as 8 | 16)}
                >
                  <option value={16}>16-bit</option>
                  <option value={8}>8-bit</option>
                </select>
              </label>
            )}
            <label className="fm-dev-field">
              <span>Size</span>
              <select
                className="fm-select"
                value={exportSize ?? ""}
                onChange={(e) => setExportSize(e.target.value ? Number(e.target.value) : null)}
              >
                {EXPORT_SIZES.map((s) => (
                  <option key={s.label} value={s.value ?? ""}>
                    {s.label}
                  </option>
                ))}
              </select>
            </label>
            <button
              type="button"
              className="fm-btn fm-btn-primary"
              disabled={exporting !== null}
              onClick={() => void startExport()}
            >
              {exporting ? (
                <Loader2 aria-hidden="true" className="fm-spin" />
              ) : (
                <Download aria-hidden="true" />
              )}
              {exporting ?? "Export"}
            </button>
            <p className="fm-small fm-muted">
              sRGB, written to the export folder on the PC (FOTOMIND_EXPORT_DIR).
            </p>
            {exports.length > 0 && (
              <ul className="fm-files">
                {exports.slice(0, 8).map((x) => (
                  <li key={x.id} title={`${x.host}: ${x.path}\n${x.engine_version}`}>
                    <span>{fileName(x.path)}</span>
                    <span className="fm-small fm-muted fm-num">
                      {x.format.toUpperCase()} {x.bit_depth}-bit · {x.width}×{x.height}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </section>
        </div>
      </aside>
    </div>
  );
}
