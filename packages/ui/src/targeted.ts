import type { DevelopSettings } from "@fotomind/api-client";
import { BAND_HUES, BAND_NAMES, type BandName } from "./DevelopControls";

/** Below this saturation a sampled colour is treated as neutral (no band to adjust). */
export const MIN_TARGET_SATURATION = 0.08;

/**
 * Maps a point on the developed preview (0..1 fractions) back to the original photo, undoing
 * crop, straighten inset, flip and 90° rotation, in the reverse order of the worker's geometry.
 * ``aspect`` is the original's width / height.
 */
export function toSourcePoint(
  u: number,
  v: number,
  settings: DevelopSettings,
  aspect: number,
): [number, number] {
  const crop = settings.crop;
  if (crop) {
    u = crop.left + u * (crop.right - crop.left);
    v = crop.top + v * (crop.bottom - crop.top);
  }
  const quarter = (settings.rotate ?? 0) % 180 !== 0;
  const straighten = settings.straighten ?? 0;
  if (straighten) {
    const w = quarter ? 1 : aspect;
    const h = quarter ? aspect : 1;
    const a = (Math.abs(straighten) * Math.PI) / 180;
    const k = Math.min(
      w / (w * Math.cos(a) + h * Math.sin(a)),
      h / (w * Math.sin(a) + h * Math.cos(a)),
    );
    // Undo the inset, then the clockwise rotation (in pixel units so the aspect is respected).
    const x = (u - 0.5) * k * w;
    const y = (v - 0.5) * k * h;
    const t = (straighten * Math.PI) / 180;
    u = 0.5 + (x * Math.cos(t) + y * Math.sin(t)) / w;
    v = 0.5 + (-x * Math.sin(t) + y * Math.cos(t)) / h;
  }
  if (settings.flip_horizontal) u = 1 - u;
  switch (settings.rotate) {
    case 90:
      return [v, 1 - u];
    case 180:
      return [1 - u, 1 - v];
    case 270:
      return [1 - v, u];
    default:
      return [u, v];
  }
}

/** Hue (degrees) and HSV saturation of an sRGB colour (0..255 channels). */
export function hueOf(r: number, g: number, b: number): { hue: number; saturation: number } {
  const max = Math.max(r, g, b);
  const min = Math.min(r, g, b);
  const delta = max - min;
  if (!max || !delta) return { hue: 0, saturation: 0 };
  let hue: number;
  if (max === r) hue = ((g - b) / delta + 6) % 6;
  else if (max === g) hue = (b - r) / delta + 2;
  else hue = (r - g) / delta + 4;
  return { hue: hue * 60, saturation: delta / max };
}

/** How much each colour band affects a hue: the two nearest bands, linearly blended. */
export function bandWeights(hue: number): Partial<Record<BandName, number>> {
  const h = ((hue % 360) + 360) % 360;
  const centres = [...BAND_NAMES.map((b) => [b, BAND_HUES[b]] as const), ["red", 360] as const];
  for (let i = 0; i < centres.length - 1; i++) {
    const [a, ha] = centres[i]!;
    const [b, hb] = centres[i + 1]!;
    if (h >= ha && h <= hb) {
      const t = (h - ha) / (hb - ha);
      return a === b ? { [a]: 1 } : { [a]: 1 - t, [b]: t };
    }
  }
  return { red: 1 };
}

/** Average colour around (u, v) of an image's pixels; null when outside. */
export function sampleColour(
  data: ImageData,
  u: number,
  v: number,
  radius = 2,
): [number, number, number] | null {
  const x0 = Math.round(u * (data.width - 1));
  const y0 = Math.round(v * (data.height - 1));
  if (x0 < 0 || y0 < 0 || x0 >= data.width || y0 >= data.height) return null;
  const sum = [0, 0, 0];
  let n = 0;
  for (let y = Math.max(0, y0 - radius); y <= Math.min(data.height - 1, y0 + radius); y++) {
    for (let x = Math.max(0, x0 - radius); x <= Math.min(data.width - 1, x0 + radius); x++) {
      const i = (y * data.width + x) * 4;
      sum[0]! += data.data[i]!;
      sum[1]! += data.data[i + 1]!;
      sum[2]! += data.data[i + 2]!;
      n++;
    }
  }
  return [sum[0]! / n, sum[1]! / n, sum[2]! / n];
}

/** Loads an image into pixel data (long edge ≤ ``maxPx``); null where canvas is unavailable. */
export function loadPixels(url: string, maxPx = 640): Promise<ImageData | null> {
  return new Promise((resolve) => {
    const img = new Image();
    img.crossOrigin = "anonymous";
    img.onload = () => {
      try {
        const scale = Math.min(1, maxPx / Math.max(img.naturalWidth, img.naturalHeight));
        const canvas = document.createElement("canvas");
        canvas.width = Math.max(1, Math.round(img.naturalWidth * scale));
        canvas.height = Math.max(1, Math.round(img.naturalHeight * scale));
        const ctx = canvas.getContext("2d");
        if (!ctx) return resolve(null);
        ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
        resolve(ctx.getImageData(0, 0, canvas.width, canvas.height));
      } catch {
        resolve(null);
      }
    };
    img.onerror = () => resolve(null);
    img.src = url;
  });
}
