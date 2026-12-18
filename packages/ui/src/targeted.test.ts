import { describe, expect, it } from "vitest";
import type { DevelopSettings } from "@fotomind/api-client";
import { bandWeights, hueOf, toSourcePoint } from "./targeted";

const at = (settings: Partial<DevelopSettings>, u: number, v: number) =>
  toSourcePoint(u, v, settings as DevelopSettings, 1.5).map((x) => Number(x.toFixed(4)));

describe("toSourcePoint", () => {
  it("undoes clockwise rotation, flip and crop", () => {
    expect(at({ rotate: 90 }, 0.2, 0.3)).toEqual([0.3, 0.8]);
    expect(at({ rotate: 270 }, 0.2, 0.3)).toEqual([0.7, 0.2]);
    expect(at({ rotate: 180, flip_horizontal: true }, 0.2, 0.3)).toEqual([0.2, 0.7]);
    expect(
      at({ crop: { left: 0.5, top: 0, right: 1, bottom: 0.5 } } as Partial<DevelopSettings>, 0, 1),
    ).toEqual([0.5, 0.5]);
  });

  it("keeps the centre fixed when straightening and moves corners inwards", () => {
    expect(at({ straighten: 15 }, 0.5, 0.5)).toEqual([0.5, 0.5]);
    const [u, v] = at({ straighten: 15 }, 0, 0);
    expect(u).toBeGreaterThan(0);
    expect(v).toBeGreaterThan(0);
  });
});

describe("band weights", () => {
  it("splits a hue between its two nearest bands", () => {
    expect(bandWeights(0)).toEqual({ red: 1, orange: 0 });
    expect(bandWeights(45)).toEqual({ orange: 0.5, yellow: 0.5 });
    expect(bandWeights(337.5)).toEqual({ magenta: 0.5, red: 0.5 });
  });

  it("reads hue and saturation from RGB", () => {
    expect(hueOf(0, 0, 255)).toEqual({ hue: 240, saturation: 1 });
    expect(hueOf(128, 128, 128).saturation).toBe(0);
  });
});
