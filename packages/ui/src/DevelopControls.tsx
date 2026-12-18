import { useRef, type CSSProperties, type KeyboardEvent, type PointerEvent } from "react";

/** Hue centre of each colour band, in degrees (matches the worker's finishing.BANDS). */
export const BAND_HUES = {
  red: 0,
  orange: 30,
  yellow: 60,
  green: 120,
  aqua: 180,
  blue: 225,
  purple: 270,
  magenta: 315,
} as const;
export type BandName = keyof typeof BAND_HUES;
export const BAND_NAMES = Object.keys(BAND_HUES) as BandName[];
export type BandValues = Record<BandName, number>;
/** What a band slider changes; sets the fader colours. */
export type BandMode = "bw" | "hue" | "saturation" | "luminance";

const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));
const swatch = (hue: number, l = 55) => `hsl(${((hue % 360) + 360) % 360} 75% ${l}%)`;
export const bandColour = (band: BandName) => swatch(BAND_HUES[band]);
export const capitalise = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

export interface SliderSpec {
  key: string;
  label: string;
  min: number;
  max: number;
  step: number;
  /** Value of double-click reset (0 unless stated). */
  neutral?: number;
  /** CSS background of the track, left to right (e.g. cold→warm for temperature). */
  track?: string;
  format(value: number): string;
}

/** One compact row: label · gradient track · value. Double-click the label or track to reset. */
export function Slider({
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
  const neutral = spec.neutral ?? 0;
  const reset = () => !disabled && onChange(neutral);
  const style = spec.track ? ({ "--fm-track": spec.track } as CSSProperties) : undefined;
  return (
    <div className={`fm-dev-slider${value !== neutral ? " fm-dev-slider-changed" : ""}`}>
      <label htmlFor={id} onDoubleClick={reset} title="Double-click to reset">
        {spec.label}
      </label>
      <input
        id={id}
        type="range"
        min={spec.min}
        max={spec.max}
        step={spec.step}
        value={value}
        disabled={disabled}
        style={style}
        aria-valuetext={spec.format(value)}
        onDoubleClick={reset}
        onChange={(e) => onChange(Number(e.target.value))}
      />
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
          if (Number.isFinite(v)) onChange(clamp(v, spec.min, spec.max));
        }}
      />
    </div>
  );
}

function faderTrack(band: BandName, mode: BandMode): string {
  const h = BAND_HUES[band];
  switch (mode) {
    case "hue":
      return `linear-gradient(to top, ${swatch(h - 30)}, ${swatch(h)}, ${swatch(h + 30)})`;
    case "saturation":
      return `linear-gradient(to top, hsl(${h} 6% 50%), ${swatch(h)})`;
    default:
      return `linear-gradient(to top, hsl(${h} 50% 10%), ${swatch(h)}, hsl(${h} 60% 92%))`;
  }
}

/**
 * Eight vertical faders, one per colour band, like an equaliser. Click or drag to set a value;
 * dragging sideways sweeps across neighbouring faders. Each fader is also a keyboard slider
 * (arrows ±1, Shift ±10, Home resets) and resets on double-click.
 */
export function BandMixer({
  label,
  mode,
  values,
  onChange,
}: {
  label: string;
  mode: BandMode;
  values: BandValues;
  onChange(values: BandValues): void;
}) {
  const stripRef = useRef<HTMLDivElement>(null);
  const drag = useRef<{ band: number; values: BandValues } | null>(null);

  function valueAt(clientY: number, track: Element): number {
    const box = track.getBoundingClientRect();
    if (!box.height) return 0;
    return Math.round(clamp((0.5 - (clientY - box.top) / box.height) * 200, -100, 100));
  }

  function columnAt(clientX: number, current: number): number {
    const strip = stripRef.current;
    if (!strip) return current;
    const box = strip.getBoundingClientRect();
    if (!box.width) return current;
    const pos = ((clientX - box.left) / box.width) * BAND_NAMES.length;
    // Small dead zone so a vertical drag that wobbles does not jump to the neighbour.
    if (Math.abs(pos - (current + 0.5)) < 0.8) return current;
    return clamp(Math.floor(pos), 0, BAND_NAMES.length - 1);
  }

  function set(band: number, clientY: number) {
    const name = BAND_NAMES[band];
    const track = stripRef.current?.querySelectorAll(".fm-fader-track")[band];
    if (!name || !track || !drag.current) return;
    drag.current.values = { ...drag.current.values, [name]: valueAt(clientY, track) };
    onChange(drag.current.values);
  }

  function onDown(e: PointerEvent<HTMLDivElement>, band: number) {
    if (e.button !== 0) return;
    e.preventDefault();
    stripRef.current?.setPointerCapture?.(e.pointerId);
    drag.current = { band, values };
    (e.currentTarget as HTMLElement).focus();
    set(band, e.clientY);
  }

  function onMove(e: PointerEvent) {
    if (!drag.current) return;
    drag.current.band = columnAt(e.clientX, drag.current.band);
    set(drag.current.band, e.clientY);
  }

  function onKey(e: KeyboardEvent, band: BandName) {
    const step = e.shiftKey ? 10 : 1;
    const current = values[band];
    const next =
      e.key === "ArrowUp" || e.key === "ArrowRight" || e.key === "PageUp"
        ? current + (e.key === "PageUp" ? 10 : step)
        : e.key === "ArrowDown" || e.key === "ArrowLeft" || e.key === "PageDown"
          ? current - (e.key === "PageDown" ? 10 : step)
          : e.key === "Home"
            ? 0
            : null;
    if (next === null) return;
    e.preventDefault();
    onChange({ ...values, [band]: clamp(next, -100, 100) });
  }

  return (
    <div
      ref={stripRef}
      className="fm-mixer"
      role="group"
      aria-label={label}
      onPointerMove={onMove}
      onPointerUp={() => (drag.current = null)}
      onPointerCancel={() => (drag.current = null)}
    >
      {BAND_NAMES.map((band, i) => {
        const v = values[band];
        return (
          <div key={band} className="fm-fader">
            <div
              className={`fm-fader-track${v ? " fm-fader-changed" : ""}`}
              style={{ background: faderTrack(band, mode) }}
              role="slider"
              tabIndex={0}
              aria-label={capitalise(band)}
              aria-orientation="vertical"
              aria-valuemin={-100}
              aria-valuemax={100}
              aria-valuenow={v}
              aria-valuetext={v > 0 ? `+${v}` : String(v)}
              title={`${capitalise(band)} ${v > 0 ? "+" : ""}${v} · double-click to reset`}
              onPointerDown={(e) => onDown(e, i)}
              onDoubleClick={() => onChange({ ...values, [band]: 0 })}
              onKeyDown={(e) => onKey(e, band)}
            >
              <span className="fm-fader-thumb" style={{ bottom: `${(v + 100) / 2}%` }} />
            </div>
            <span className="fm-fader-value fm-num">{v > 0 ? `+${v}` : v}</span>
            <span className="fm-dev-swatch" style={{ background: bandColour(band) }} />
          </div>
        );
      })}
    </div>
  );
}

export interface GradeZoneValue {
  hue: number;
  saturation: number;
}

/**
 * Colour wheel for split toning: the puck's angle is the hue and its distance from the centre
 * the strength. Drag anywhere on the wheel; arrows change hue (←/→) and strength (↑/↓).
 */
export function GradeWheel({
  label,
  value,
  onChange,
}: {
  label: string;
  value: GradeZoneValue;
  onChange(value: GradeZoneValue): void;
}) {
  const wheelRef = useRef<HTMLDivElement>(null);
  const dragging = useRef(false);

  function fromPointer(e: PointerEvent) {
    const box = wheelRef.current?.getBoundingClientRect();
    if (!box || !box.width) return;
    const dx = e.clientX - (box.left + box.width / 2);
    const dy = e.clientY - (box.top + box.height / 2);
    const hue = Math.round(((Math.atan2(dx, -dy) * 180) / Math.PI + 360) % 360);
    const saturation = Math.round(clamp(Math.hypot(dx, dy) / (box.width / 2), 0, 1) * 100);
    onChange({ hue, saturation });
  }

  function onKey(e: KeyboardEvent) {
    const step = e.shiftKey ? 10 : 2;
    const moves: Partial<Record<string, GradeZoneValue>> = {
      ArrowLeft: { ...value, hue: (value.hue - step + 360) % 360 },
      ArrowRight: { ...value, hue: (value.hue + step) % 360 },
      ArrowUp: { ...value, saturation: clamp(value.saturation + step, 0, 100) },
      ArrowDown: { ...value, saturation: clamp(value.saturation - step, 0, 100) },
      Home: { hue: value.hue, saturation: 0 },
    };
    const next = moves[e.key];
    if (next) {
      e.preventDefault();
      onChange(next);
    }
  }

  const r = value.saturation / 100;
  const rad = (value.hue * Math.PI) / 180;
  return (
    <div className="fm-wheel-box">
      <div
        ref={wheelRef}
        className="fm-wheel"
        role="slider"
        tabIndex={0}
        aria-label={`${label} colour`}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={value.saturation}
        aria-valuetext={`hue ${value.hue}°, strength ${value.saturation}`}
        title="Drag to pick a tint · double-click to reset"
        onPointerDown={(e) => {
          if (e.button !== 0) return;
          e.preventDefault();
          wheelRef.current?.setPointerCapture?.(e.pointerId);
          wheelRef.current?.focus();
          dragging.current = true;
          fromPointer(e);
        }}
        onPointerMove={(e) => dragging.current && fromPointer(e)}
        onPointerUp={() => (dragging.current = false)}
        onPointerCancel={() => (dragging.current = false)}
        onDoubleClick={() => onChange({ hue: value.hue, saturation: 0 })}
        onKeyDown={onKey}
      >
        <span
          className="fm-wheel-puck"
          style={{
            left: `${50 + 50 * r * Math.sin(rad)}%`,
            top: `${50 - 50 * r * Math.cos(rad)}%`,
            background: value.saturation ? swatch(value.hue) : undefined,
          }}
        />
      </div>
      <span className="fm-small">{label}</span>
      <span className="fm-small fm-muted fm-num">
        {value.saturation ? `${value.hue}° · ${value.saturation}` : "—"}
      </span>
    </div>
  );
}
