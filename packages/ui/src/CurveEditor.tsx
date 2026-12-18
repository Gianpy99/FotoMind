import { useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import type { DevelopSettings } from "@fotomind/api-client";

export type ToneCurve = NonNullable<DevelopSettings["tone_curve"]>;
export type CurveChannel = "rgb" | "red" | "green" | "blue";
type Point = [number, number];

const CHANNELS: { id: CurveChannel; label: string; colour: string }[] = [
  { id: "rgb", label: "RGB", colour: "currentColor" },
  { id: "red", label: "Red", colour: "#e5484d" },
  { id: "green", label: "Green", colour: "#46a758" },
  { id: "blue", label: "Blue", colour: "#3e63dd" },
];
const MAX_POINTS = 16;
const MIN_GAP = 0.02;
const SIZE = 200;

export const CURVE_PRESETS: { label: string; points: Point[] }[] = [
  { label: "Linear", points: [] },
  {
    label: "Medium contrast",
    points: [
      [0.25, 0.21],
      [0.75, 0.79],
    ],
  },
  {
    label: "Strong contrast",
    points: [
      [0.25, 0.16],
      [0.75, 0.85],
    ],
  },
  {
    label: "Matte",
    points: [
      [0, 0.07],
      [0.3, 0.3],
      [1, 0.96],
    ],
  },
];

const round = (v: number) => Math.round(Math.min(1, Math.max(0, v)) * 1000) / 1000;

/** The curve's points including the implied (0,0) and (1,1) end points. */
function withEnds(points: Point[]): Point[] {
  const pts = [...points].sort((a, b) => a[0] - b[0]);
  if (!pts.length || pointAt(pts, 0)[0] > 0) pts.unshift([0, 0]);
  if (pointAt(pts, pts.length - 1)[0] < 1) pts.push([1, 1]);
  return pts;
}

const at = (values: number[], i: number) => values[i] ?? 0;
const pointAt = (points: Point[], i: number): Point => points[i] ?? [0, 0];

/** Monotone cubic interpolation (Fritsch–Carlson), the same curve the worker renders. */
export function curvePath(points: Point[], samples = 64): string {
  const pts = withEnds(points);
  const xv = pts.map((p) => p[0]);
  const yv = pts.map((p) => p[1]);
  const x = (i: number) => at(xv, i);
  const y = (i: number) => at(yv, i);
  const n = pts.length;
  const dv = xv.slice(1).map((xi, i) => (y(i + 1) - y(i)) / (xi - x(i)));
  const d = (i: number) => at(dv, i);
  const m = xv.map((_, i) =>
    i === 0 ? d(0) : i === n - 1 ? d(n - 2) : d(i - 1) * d(i) > 0 ? (d(i - 1) + d(i)) / 2 : 0,
  );
  dv.forEach((slope, i) => {
    if (slope === 0) {
      m[i] = m[i + 1] = 0;
      return;
    }
    const a = at(m, i) / slope;
    const b = at(m, i + 1) / slope;
    const s = a * a + b * b;
    if (s > 9) {
      const tau = 3 / Math.sqrt(s);
      m[i] = tau * a * slope;
      m[i + 1] = tau * b * slope;
    }
  });
  const out: string[] = [];
  for (let k = 0; k <= samples; k++) {
    const xs = k / samples;
    let i = 0;
    while (i < n - 2 && xs > x(i + 1)) i++;
    const h = x(i + 1) - x(i);
    const t = (xs - x(i)) / h;
    const v =
      (2 * t ** 3 - 3 * t ** 2 + 1) * y(i) +
      (t ** 3 - 2 * t ** 2 + t) * h * at(m, i) +
      (-2 * t ** 3 + 3 * t ** 2) * y(i + 1) +
      (t ** 3 - t ** 2) * h * at(m, i + 1);
    const out01 = Math.min(1, Math.max(0, v));
    out.push(`${k ? "L" : "M"}${(xs * SIZE).toFixed(1)},${((1 - out01) * SIZE).toFixed(1)}`);
  }
  return out.join(" ");
}

export function CurveEditor({
  value,
  onChange,
}: {
  value: ToneCurve | null | undefined;
  onChange(curve: ToneCurve | null): void;
}) {
  const [channel, setChannel] = useState<CurveChannel>("rgb");
  const [active, setActive] = useState<number | null>(null);
  const svgRef = useRef<SVGSVGElement>(null);
  const dragging = useRef<number | null>(null);
  const curve: Partial<ToneCurve> = value ?? {};
  const points = withEnds((curve[channel] ?? []) as Point[]);

  function save(next: Point[]) {
    const updated: ToneCurve = {
      rgb: curve.rgb ?? [],
      red: curve.red ?? [],
      green: curve.green ?? [],
      blue: curve.blue ?? [],
      [channel]: next.map(([px, py]) => [round(px), round(py)]),
    };
    const empty = (["rgb", "red", "green", "blue"] as const).every((c) => {
      const pts = updated[c] ?? [];
      return (
        pts.length === 0 ||
        (pts.length === 2 && pts.every(([px, py]) => px === py && (px === 0 || px === 1)))
      );
    });
    onChange(empty ? null : updated);
  }

  /** Move point ``i`` to (x, y), keeping it between its neighbours (end points keep their x). */
  function moveTo(i: number, x: number, y: number) {
    const next = points.map((p) => [...p] as Point);
    const last = next.length - 1;
    const lo = i === 0 ? 0 : pointAt(next, i - 1)[0] + MIN_GAP;
    const hi = i === last ? 1 : pointAt(next, i + 1)[0] - MIN_GAP;
    next[i] = [i === 0 || i === last ? pointAt(next, i)[0] : Math.min(hi, Math.max(lo, x)), y];
    save(next);
  }

  function remove(i: number) {
    if (i === 0 || i === points.length - 1) return;
    setActive(null);
    save(points.filter((_, k) => k !== i));
  }

  function toUnit(e: PointerEvent): Point {
    const box = svgRef.current?.getBoundingClientRect();
    if (!box || !box.width) return [0, 0];
    return [
      Math.min(1, Math.max(0, (e.clientX - box.left) / box.width)),
      Math.min(1, Math.max(0, 1 - (e.clientY - box.top) / box.height)),
    ];
  }

  function onBackgroundDown(e: PointerEvent<SVGSVGElement>) {
    if (e.button !== 0 || points.length >= MAX_POINTS) return;
    const [x, y] = toUnit(e);
    const i = points.findIndex((p) => p[0] > x);
    if (i <= 0 || x - pointAt(points, i - 1)[0] < MIN_GAP || pointAt(points, i)[0] - x < MIN_GAP)
      return;
    const next = [...points.slice(0, i), [x, y] as Point, ...points.slice(i)];
    save(next);
    dragging.current = i;
    setActive(i);
    svgRef.current?.setPointerCapture?.(e.pointerId);
  }

  function onPointDown(e: PointerEvent, i: number) {
    e.stopPropagation();
    dragging.current = i;
    setActive(i);
    svgRef.current?.setPointerCapture?.(e.pointerId);
  }

  function onMove(e: PointerEvent) {
    if (dragging.current === null) return;
    const [x, y] = toUnit(e);
    moveTo(dragging.current, x, y);
  }

  function onKey(e: KeyboardEvent, i: number) {
    const step = e.shiftKey ? 0.05 : 0.01;
    const [x, y] = pointAt(points, i);
    const moves: Partial<Record<string, Point>> = {
      ArrowUp: [x, Math.min(1, y + step)],
      ArrowDown: [x, Math.max(0, y - step)],
      ArrowLeft: [x - step, y],
      ArrowRight: [x + step, y],
    };
    const move = moves[e.key];
    if (move) {
      e.preventDefault();
      moveTo(i, move[0], move[1]);
    } else if (e.key === "Delete" || e.key === "Backspace") {
      e.preventDefault();
      remove(i);
    }
  }

  const colour = CHANNELS.find((c) => c.id === channel)?.colour ?? "currentColor";
  return (
    <div className="fm-curve">
      <div className="fm-segmented" role="radiogroup" aria-label="Curve channel">
        {CHANNELS.map((c) => (
          <label key={c.id}>
            <input
              type="radio"
              name="fm-curve-channel"
              checked={channel === c.id}
              onChange={() => {
                setChannel(c.id);
                setActive(null);
              }}
            />
            {c.label}
          </label>
        ))}
      </div>
      <svg
        ref={svgRef}
        className="fm-curve-graph"
        viewBox={`0 0 ${SIZE} ${SIZE}`}
        role="group"
        aria-label={`${CHANNELS.find((c) => c.id === channel)?.label} tone curve`}
        onPointerDown={onBackgroundDown}
        onPointerMove={onMove}
        onPointerUp={() => (dragging.current = null)}
        onPointerCancel={() => (dragging.current = null)}
      >
        {[0.25, 0.5, 0.75].map((g) => (
          <g key={g} className="fm-curve-grid">
            <line x1={g * SIZE} y1={0} x2={g * SIZE} y2={SIZE} />
            <line x1={0} y1={g * SIZE} x2={SIZE} y2={g * SIZE} />
          </g>
        ))}
        <line className="fm-curve-diagonal" x1={0} y1={SIZE} x2={SIZE} y2={0} />
        <path className="fm-curve-line" d={curvePath(points)} style={{ stroke: colour }} />
        {points.map(([x, y], i) => (
          <circle
            key={i}
            className={`fm-curve-point${active === i ? " fm-curve-point-active" : ""}`}
            cx={x * SIZE}
            cy={(1 - y) * SIZE}
            r={5}
            tabIndex={0}
            role="slider"
            aria-label={`Curve point ${i + 1}`}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={Math.round(y * 100)}
            aria-valuetext={`input ${Math.round(x * 100)}%, output ${Math.round(y * 100)}%`}
            onPointerDown={(e) => onPointDown(e, i)}
            onDoubleClick={() => remove(i)}
            onFocus={() => setActive(i)}
            onKeyDown={(e) => onKey(e, i)}
          />
        ))}
      </svg>
      <p className="fm-small fm-muted">
        Click to add a point, drag to shape, double-click (or Delete) to remove.
      </p>
      <div className="fm-dev-row fm-wrap">
        {CURVE_PRESETS.map((preset) => (
          <button
            key={preset.label}
            type="button"
            className="fm-btn fm-btn-ghost fm-btn-sm"
            onClick={() => {
              setActive(null);
              save(withEnds(preset.points));
            }}
          >
            {preset.label}
          </button>
        ))}
      </div>
    </div>
  );
}
