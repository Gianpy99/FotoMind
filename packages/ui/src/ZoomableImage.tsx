import { useEffect, useRef, useState, type ReactNode } from "react";
import { Maximize } from "lucide-react";

const MAX_ZOOM = 8;

type View = { zoom: number; x: number; y: number };
const FIT: View = { zoom: 1, x: 0, y: 0 };

// Keeps the zoomed image covering the box so it can't be panned out of sight.
function clamp(v: View, box: HTMLElement | null, img: HTMLImageElement | null): View {
  if (!box || !img) return v;
  const mx = Math.max(0, (img.offsetWidth * v.zoom - box.clientWidth) / 2);
  const my = Math.max(0, (img.offsetHeight * v.zoom - box.clientHeight) / 2);
  return {
    zoom: v.zoom,
    x: Math.min(mx, Math.max(-mx, v.x)),
    y: Math.min(my, Math.max(-my, v.y)),
  };
}

// Zooms keeping the point under the cursor still (the image is centred in the box).
function zoomView(
  v: View,
  target: number,
  box: HTMLElement,
  img: HTMLImageElement,
  clientX: number,
  clientY: number,
): View {
  const zoom = Math.min(MAX_ZOOM, Math.max(1, target));
  if (zoom === 1) return FIT;
  const rect = box.getBoundingClientRect();
  const px = clientX - (rect.left + rect.width / 2);
  const py = clientY - (rect.top + rect.height / 2);
  const k = zoom / v.zoom;
  return clamp({ zoom, x: px - (px - v.x) * k, y: py - (py - v.y) * k }, box, img);
}
/** A tool that takes over left-button drags on the image (e.g. targeted adjustment). */
export interface ImageTool {
  /** Pointer pressed at (u, v): fractions of the displayed image; false = not handled. */
  start(u: number, v: number): boolean;
  /** Pointer moved by (dx, dy) screen pixels since ``start``. */
  drag(dx: number, dy: number): void;
  end(): void;
}

type Props = {
  src: string;
  alt: string;
  imgClassName?: string;
  className?: string;
  /** Changing this (e.g. another asset) returns to the fitted view. */
  resetKey?: string;
  busy?: boolean;
  tool?: ImageTool | null;
  children?: ReactNode;
};

/**
 * Image fitted to its box with wheel/pinch zoom around the cursor, drag to pan and
 * double-click to toggle between fit and 1:1 preview pixels.
 */
export function ZoomableImage({
  src,
  alt,
  imgClassName,
  className,
  resetKey,
  busy,
  tool,
  children,
}: Props) {
  const boxRef = useRef<HTMLDivElement>(null);
  const imgRef = useRef<HTMLImageElement>(null);
  const [view, setView] = useState<View>(FIT);
  const [drag, setDrag] = useState<{ x: number; y: number; vx: number; vy: number } | null>(null);
  const toolDrag = useRef<{ x: number; y: number } | null>(null);

  const [shownKey, setShownKey] = useState(resetKey);
  if (shownKey !== resetKey) {
    setShownKey(resetKey);
    setView(FIT);
  }

  const zoomAt = (next: (zoom: number) => number, clientX: number, clientY: number) => {
    const box = boxRef.current;
    const img = imgRef.current;
    if (box && img) setView((v) => zoomView(v, next(v.zoom), box, img, clientX, clientY));
  };

  // Non-passive so the wheel/pinch zooms the photo instead of scrolling or zooming the page.
  useEffect(() => {
    const box = boxRef.current;
    if (!box) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const delta = e.deltaY * (e.deltaMode === 1 ? 16 : 1);
      const factor = Math.exp(-delta * (e.ctrlKey ? 0.01 : 0.002));
      const img = imgRef.current;
      if (img) setView((v) => zoomView(v, v.zoom * factor, box, img, e.clientX, e.clientY));
    };
    box.addEventListener("wheel", onWheel, { passive: false });
    return () => box.removeEventListener("wheel", onWheel);
  }, []);

  const oneToOne = () => {
    const img = imgRef.current;
    const native = img && img.offsetWidth ? img.naturalWidth / img.offsetWidth : 0;
    return Math.min(MAX_ZOOM, Math.max(2, native));
  };
  const zoomed = view.zoom > 1;

  return (
    <div
      ref={boxRef}
      className={`fm-zoom${zoomed ? " fm-zoom-active" : ""}${className ? ` ${className}` : ""}`}
      aria-busy={busy}
      title={zoomed ? undefined : "Scroll to zoom · double-click for 1:1"}
      onDoubleClick={(e) => {
        if (zoomed) setView(FIT);
        else zoomAt(oneToOne, e.clientX, e.clientY);
      }}
      onPointerDown={(e) => {
        if (tool && e.button === 0 && imgRef.current) {
          const r = imgRef.current.getBoundingClientRect();
          const u = r.width ? (e.clientX - r.left) / r.width : -1;
          const v = r.height ? (e.clientY - r.top) / r.height : -1;
          if (u >= 0 && u <= 1 && v >= 0 && v <= 1 && tool.start(u, v)) {
            e.preventDefault();
            e.currentTarget.setPointerCapture(e.pointerId);
            toolDrag.current = { x: e.clientX, y: e.clientY };
          }
          return;
        }
        if (!zoomed || e.button !== 0) return;
        e.currentTarget.setPointerCapture(e.pointerId);
        setDrag({ x: e.clientX, y: e.clientY, vx: view.x, vy: view.y });
      }}
      onPointerMove={(e) => {
        if (toolDrag.current && tool) {
          tool.drag(e.clientX - toolDrag.current.x, e.clientY - toolDrag.current.y);
          return;
        }
        if (!drag) return;
        setView((v) =>
          clamp(
            { zoom: v.zoom, x: drag.vx + e.clientX - drag.x, y: drag.vy + e.clientY - drag.y },
            boxRef.current,
            imgRef.current,
          ),
        );
      }}
      onPointerUp={() => {
        if (toolDrag.current) tool?.end();
        toolDrag.current = null;
        setDrag(null);
      }}
      onPointerCancel={() => {
        if (toolDrag.current) tool?.end();
        toolDrag.current = null;
        setDrag(null);
      }}
    >
      <img
        ref={imgRef}
        src={src}
        alt={alt}
        draggable={false}
        className={imgClassName}
        style={{
          transform: `translate(${view.x}px, ${view.y}px) scale(${view.zoom})`,
          cursor: tool ? "ns-resize" : zoomed ? (drag ? "grabbing" : "grab") : "zoom-in",
        }}
      />
      {zoomed && (
        <div className="fm-zoom-tools">
          <span className="fm-num">{view.zoom.toFixed(1)}×</span>
          <button
            type="button"
            className="fm-btn fm-btn-sm"
            onClick={() => setView(FIT)}
            onDoubleClick={(e) => e.stopPropagation()}
            onPointerDown={(e) => e.stopPropagation()}
          >
            <Maximize aria-hidden="true" />
            Fit
          </button>
        </div>
      )}
      {children}
    </div>
  );
}
