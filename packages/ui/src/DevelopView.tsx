import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import {
  ArrowLeft,
  Copy,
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
import { errorMessage } from "./format";
import { ZoomableImage } from "./ZoomableImage";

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
};

type NumericKey =
  | "exposure"
  | "temperature"
  | "tint"
  | "contrast"
  | "highlights"
  | "shadows"
  | "saturation"
  | "straighten";

interface SliderSpec {
  key: NumericKey;
  label: string;
  min: number;
  max: number;
  step: number;
  format(value: number): string;
}

const signed = (value: number) => (value > 0 ? `+${value}` : String(value));
const SLIDERS: Record<NumericKey, SliderSpec> = {
  exposure: {
    key: "exposure",
    label: "Exposure",
    min: -5,
    max: 5,
    step: 0.05,
    format: (v) => `${signed(Number(v.toFixed(2)))} EV`,
  },
  temperature: {
    key: "temperature",
    label: "Temperature",
    min: -100,
    max: 100,
    step: 1,
    format: signed,
  },
  tint: { key: "tint", label: "Tint", min: -100, max: 100, step: 1, format: signed },
  contrast: { key: "contrast", label: "Contrast", min: -100, max: 100, step: 1, format: signed },
  highlights: {
    key: "highlights",
    label: "Highlights",
    min: -100,
    max: 100,
    step: 1,
    format: signed,
  },
  shadows: { key: "shadows", label: "Shadows", min: -100, max: 100, step: 1, format: signed },
  saturation: {
    key: "saturation",
    label: "Saturation",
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
  "Exposure & tone": ["exposure", "contrast", "highlights", "shadows"],
  Colour: ["saturation"],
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
const sameSettings = (a: DevelopSettings, b: DevelopSettings) =>
  JSON.stringify(a) === JSON.stringify(b);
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

function Slider({
  spec,
  value,
  disabled,
  onChange,
}: {
  spec: SliderSpec;
  value: number;
  disabled?: boolean;
  onChange(value: number): void;
}) {
  const id = `fm-dev-${spec.key}`;
  return (
    <div className="fm-dev-slider">
      <div className="fm-dev-slider-head">
        <label htmlFor={id} onDoubleClick={() => onChange(0)} title="Double-click to reset">
          {spec.label}
        </label>
        <input
          type="number"
          className="fm-dev-number fm-num"
          aria-label={`${spec.label} value`}
          min={spec.min}
          max={spec.max}
          step={spec.step}
          value={value}
          disabled={disabled}
          onChange={(e) => {
            const v = Number(e.target.value);
            if (Number.isFinite(v)) onChange(Math.min(spec.max, Math.max(spec.min, v)));
          }}
        />
        <button
          type="button"
          className="fm-icon-btn fm-icon-btn-sm"
          aria-label={`Reset ${spec.label}`}
          title={`Reset ${spec.label}`}
          disabled={disabled || value === 0}
          onClick={() => onChange(0)}
        >
          <RotateCcw aria-hidden="true" />
        </button>
      </div>
      <input
        id={id}
        type="range"
        min={spec.min}
        max={spec.max}
        step={spec.step}
        value={value}
        disabled={disabled}
        aria-valuetext={spec.format(value)}
        onChange={(e) => onChange(Number(e.target.value))}
      />
    </div>
  );
}

function Section({
  title,
  changed,
  onReset,
  children,
}: {
  title: string;
  changed: boolean;
  onReset(): void;
  children: ReactNode;
}) {
  return (
    <section className="fm-panel-section fm-dev-section" aria-label={title}>
      <div className="fm-panel-head">
        <h3>{title}</h3>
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
      {children}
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
      draftRef.current = s.settings;
      setDraft(s.settings);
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
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [undo, redo]);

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
    keys.some((k) => JSON.stringify(draft[k]) !== JSON.stringify(ORIGINAL_SETTINGS[k]));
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
    <Slider spec={SLIDERS[key]} value={draft[key]} onChange={(v) => change({ [key]: v })} />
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
                  {mode === "as_shot" ? "As shot" : "Auto"}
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
          </Section>

          <Section {...sectionProps("Colour")}>{slider("saturation")}</Section>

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
