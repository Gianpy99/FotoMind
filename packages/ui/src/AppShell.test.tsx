// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type {
  Album,
  AssetSummary,
  DevelopSettings,
  EditSession,
  FotoMindClient,
  Job,
  Place,
  StorageRoot,
} from "@fotomind/api-client";
import { AppShell } from "./AppShell";
import { ORIGINAL_SETTINGS } from "./DevelopView";

function editSession(extra: Partial<EditSession> = {}): EditSession {
  return {
    id: "s1",
    asset_id: "a1",
    parent_session_id: null,
    name: "Version 1",
    engine: "libraw",
    head_seq: 0,
    can_undo: false,
    can_redo: false,
    settings: ORIGINAL_SETTINGS,
    steps: [],
    render_key: "k0",
    preview_url: null,
    preview_current: false,
    preview_engine_version: null,
    created_by: "gianpaolo",
    created_at: "2024-07-14T16:30:00Z",
    updated_at: "2024-07-14T16:30:00Z",
    ...extra,
  };
}

function asset(n: number, extra: Partial<AssetSummary> = {}): AssetSummary {
  return {
    id: `a${n}`,
    asset_type: "photo",
    display_name: `IMG_${n}.jpg`,
    sort_at: "2024-07-14T16:30:00Z",
    captured_at: "2024-07-14T16:30:00Z",
    width: 4000,
    height: 3000,
    duration_s: null,
    rating: 0,
    availability: "online",
    tags: [],
    thumbnail_url: `/api/v1/assets/a${n}/thumbnail?v=abc`,
    preview_url: null,
    has_raw: false,
    is_paired: false,
    title: null,
    location: null,
    ...extra,
  };
}

const root: StorageRoot = {
  id: "r1",
  label: "DesktopImages",
  host: "pc",
  path: "C:\\Photos",
  volume_id: null,
  availability: "online",
  exclude_patterns: [],
  last_scan_at: null,
  created_at: "2024-07-14T16:30:00Z",
  file_count: 2,
  missing_count: 0,
};

const album: Album = {
  id: "al1",
  name: "Rome",
  description: null,
  cover_asset_id: "a1",
  cover_thumbnail_url: "/api/v1/assets/a1/thumbnail?v=abc",
  asset_count: 1,
  created_by: "gianpaolo",
  created_at: "2024-07-14T16:30:00Z",
  updated_at: "2024-07-14T16:30:00Z",
};

const queuedJob: Job = {
  id: "j1",
  job_type: "scan_root",
  status: "queued",
  host: "pc",
  storage_root_id: "r1",
  progress_done: 0,
  progress_total: null,
  message: null,
  error: null,
  result: {},
  params: {},
  attempts: 0,
  requested_by: "gianpaolo",
  created_at: "2024-07-14T16:30:00Z",
  started_at: null,
  heartbeat_at: null,
  finished_at: null,
};

const rome: Place = {
  name: "Rome",
  label: "Rome, Italy",
  kind: "city",
  country_code: "IT",
  latitude: 41.89,
  longitude: 12.48,
};

function makeClient(overrides: Partial<FotoMindClient> = {}): FotoMindClient {
  return {
    health: async () => ({ status: "ok", version: "0.1.0" }),
    me: async () => ({ username: "gianpaolo", groups: ["family"] }),
    systemStatus: async () => ({
      status: "ok",
      version: "0.1.0",
      environment: "test",
      database: { status: "ok", latency_ms: 1, server_version: "15.8", detail: null },
    }),
    listAssets: async () => ({
      items: [asset(1), asset(2, { asset_type: "video", duration_s: 75 })],
      total: 2,
      next_cursor: null,
    }),
    getAsset: async (id) => ({
      ...asset(Number(id.slice(1))),
      camera_make: "Canon",
      camera_model: "EOS R6",
      lens_model: null,
      description: null,
      edited_fields: [],
      file_values: {},
      location_near: null,
      metadata: { f_number: 2.8, exposure_time: "1/250", iso: 400 },
      tags: ["family"],
      albums: [],
      files: [
        {
          id: "f1",
          storage_root_id: "r1",
          storage_root_label: "DesktopImages",
          relative_path: `2024/IMG_${id.slice(1)}.jpg`,
          role: "original",
          mime_type: "image/jpeg",
          size_bytes: 2_500_000,
          mtime: "2024-07-14T16:30:00Z",
          sha256: "0".repeat(64),
          availability: "online",
          backup_state: "unknown",
          last_seen_at: "2024-07-14T16:30:00Z",
        },
      ],
    }),
    listRoots: async () => [root],
    scanRoot: async () => queuedJob,
    listJobs: async () => [],
    cancelJob: async () => ({ ...queuedJob, status: "cancelled" }),
    updateRoot: async (_id, body) => ({ ...root, ...body }) as StorageRoot,
    facets: async () => ({
      cameras: [{ value: "EOS R6", count: 2 }],
      tags: [{ value: "family", count: 1 }],
      years: [{ value: "2024", count: 2 }],
      types: [
        { value: "photo", count: 1 },
        { value: "video", count: 1 },
      ],
      total: 2,
      located: 1,
    }),
    searchPlaces: async () => [rome],
    tagPlaces: async () => ({
      suggestions: [{ tag: "rome", count: 3, candidates: [rome] }],
      decided: [],
      attribution: "Place names © GeoNames (CC BY 4.0)",
    }),
    decideTagPlace: async (body) => ({
      suggestions: [],
      decided: [
        {
          tag: body.tag,
          count: 3,
          status: "confirmed",
          label: rome.label,
          kind: "city",
          latitude: rome.latitude,
          longitude: rome.longitude,
        },
      ],
      attribution: "Place names © GeoNames (CC BY 4.0)",
    }),
    mapAssets: async () => ({
      items: [
        {
          id: "a1",
          asset_type: "photo",
          display_name: "IMG_1.jpg",
          thumbnail_url: "/api/v1/assets/a1/thumbnail?v=abc",
          sort_at: "2024-07-14T16:30:00Z",
          latitude: 41.89,
          longitude: 12.48,
          source: "file",
        },
      ],
      truncated: false,
    }),
    updateAsset: async (id, body) => ({
      ...(await makeClient().getAsset(id)),
      ...(body.rating != null ? { rating: body.rating } : {}),
      ...(body.tags ? { tags: body.tags } : {}),
    }),
    bulkUpdateAssets: async (body) => ({ updated: body.asset_ids.length }),
    listAlbums: async () => [album],
    getAlbum: async () => album,
    createAlbum: async (body) => ({ ...album, id: "al2", name: body.name }),
    updateAlbum: async (_id, body) => ({ ...album, name: body.name ?? album.name }),
    deleteAlbum: async () => undefined,
    addToAlbum: async () => album,
    removeFromAlbum: async () => ({ ...album, asset_count: 0 }),
    searchStatus: async () => ({
      semantic_enabled: true,
      model_id: "onnx-community/siglip2-base-patch16-224-ONNX",
      indexed: 2,
      captioned: 0,
      total: 2,
      ai_parser_enabled: false,
      ai_parser_model: null,
    }),
    triggerReindex: async () => ({
      ...queuedJob,
      job_type: "embed_library",
      storage_root_id: null,
    }),
    triggerCaption: async () => ({
      ...queuedJob,
      job_type: "caption_library",
      storage_root_id: null,
    }),
    semanticSearch: async (params) => ({
      items: [{ asset: asset(1), score: 0.21, match: "semantic" }],
      total: 1,
      model_id: "onnx-community/siglip2-base-patch16-224-ONNX",
      semantic_used: true,
      parsed: {
        semantic_query: params.q,
        keyword_query: params.q,
        provider: "none",
      },
    }),
    getJob: async (id) => ({ ...queuedJob, id, job_type: "render_edit", status: "succeeded" }),
    developEngines: async () => [
      { id: "libraw", label: "LibRaw", lens_correction: false, description: "Built-in" },
    ],
    listEditSessions: async () => [],
    createEditSession: async (assetId) => editSession({ asset_id: assetId }),
    getEditSession: async () => editSession(),
    updateEditSession: async () => editSession(),
    deleteEditSession: async () => undefined,
    addEditStep: async (_id, settings) =>
      editSession({ settings, head_seq: 1, can_undo: true, steps: [] }),
    undoEdit: async () => editSession(),
    redoEdit: async () => editSession(),
    resetEdit: async () => editSession(),
    setEditHead: async () => editSession(),
    requestEditPreview: async () => ({ session: editSession(), job: null }),
    createExport: async () => ({ ...queuedJob, job_type: "export_edit" }),
    autoDevelop: async (assetIds) => ({
      job: { ...queuedJob, job_type: "auto_develop" },
      queued: assetIds.length - 1,
      skipped: 1,
    }),
    autoSettings: async () => ({ job: { ...queuedJob, job_type: "analyse_edit" } }),
    listExports: async () => [],
    url: (path) => path,
    ...overrides,
  };
}

afterEach(() => {
  cleanup();
  localStorage.removeItem("fotomind.groupBy");
});

describe("AppShell", () => {
  it("shows the portal user and the library grid", async () => {
    render(<AppShell client={makeClient()} surface="web" />);
    expect(await screen.findByText("gianpaolo")).toBeTruthy();
    expect(await screen.findByAltText("IMG_1.jpg")).toBeTruthy();
    expect(screen.getByText("2 items")).toBeTruthy();
    expect(screen.getByText(/1:15/)).toBeTruthy();
  });

  it("reports an unavailable API", async () => {
    const failing = makeClient({ me: () => Promise.reject(new Error("HTTP 401")) });
    render(<AppShell client={failing} surface="web" />);
    expect((await screen.findByRole("alert")).textContent).toContain("HTTP 401");
  });

  it("inspects on click, opens the viewer on a second click and navigates", async () => {
    render(<AppShell client={makeClient()} surface="web" />);
    fireEvent.click(await screen.findByTitle("IMG_1.jpg"));
    expect(await screen.findByText("Canon EOS R6")).toBeTruthy();
    expect(screen.getByText("DesktopImages/2024/IMG_1.jpg")).toBeTruthy();
    expect(screen.queryByRole("dialog")).toBeNull();

    // Arrow keys move the inspected item in the grid.
    fireEvent.keyDown(window, { key: "ArrowRight" });
    expect(await screen.findByText("DesktopImages/2024/IMG_2.jpg")).toBeTruthy();
    fireEvent.keyDown(window, { key: "ArrowLeft" });
    expect(await screen.findByText("DesktopImages/2024/IMG_1.jpg")).toBeTruthy();

    fireEvent.click(screen.getByAltText("IMG_1.jpg"));
    const dialog = await screen.findByRole("dialog", { name: "IMG_1.jpg" });
    expect(await within(dialog).findByText("Canon EOS R6")).toBeTruthy();
    fireEvent.keyDown(window, { key: "ArrowRight" });
    expect(await screen.findByRole("dialog", { name: "IMG_2.jpg" })).toBeTruthy();

    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
    // The last viewed item stays inspected.
    expect(await screen.findByText("DesktopImages/2024/IMG_2.jpg")).toBeTruthy();
  });

  it("shows an empty-library hint", async () => {
    const empty = makeClient({
      listAssets: async () => ({ items: [], total: 0, next_cursor: null }),
    });
    render(<AppShell client={empty} surface="web" />);
    expect(await screen.findByText(/Nothing catalogued yet/)).toBeTruthy();
  });

  it("lists sources, queues a scan and shows system status", async () => {
    const scanRoot = vi.fn(async () => queuedJob);
    const listJobs = vi
      .fn<FotoMindClient["listJobs"]>()
      .mockResolvedValueOnce([])
      .mockResolvedValue([queuedJob]);
    render(<AppShell client={makeClient({ scanRoot, listJobs })} surface="web" />);
    fireEvent.click(await screen.findByRole("button", { name: "Sources & jobs" }));

    fireEvent.click(await screen.findByRole("button", { name: "Scan now" }));
    expect(scanRoot).toHaveBeenCalledWith("r1");
    expect(await screen.findByRole("button", { name: "Scanning…" })).toBeTruthy();
    expect(screen.getByText("queued")).toBeTruthy();
    expect(await screen.findByText(/PostgreSQL 15\.8/)).toBeTruthy();
  });

  it("searches with debounce and filters by facets", async () => {
    const listAssets = vi.fn(makeClient().listAssets);
    const semanticSearch = vi.fn(makeClient().semanticSearch);
    render(<AppShell client={makeClient({ listAssets, semanticSearch })} surface="web" />);
    await screen.findByAltText("IMG_1.jpg");

    fireEvent.change(screen.getByRole("searchbox", { name: "Search" }), {
      target: { value: "rome" },
    });
    await waitFor(() =>
      expect(semanticSearch).toHaveBeenLastCalledWith(expect.objectContaining({ q: "rome" })),
    );

    fireEvent.click(screen.getByRole("button", { name: "Filter" }));
    fireEvent.change(await screen.findByRole("combobox", { name: "Year" }), {
      target: { value: "2024" },
    });
    await waitFor(() =>
      expect(semanticSearch).toHaveBeenLastCalledWith(
        expect.objectContaining({ q: "rome", date_from: "2024-01-01", date_to: "2024-12-31" }),
      ),
    );
    fireEvent.click(screen.getByRole("button", { name: "Clear filters" }));
    await waitFor(() =>
      expect(listAssets).toHaveBeenLastCalledWith(
        expect.not.objectContaining({ q: expect.anything() }),
      ),
    );
  });

  it("rates and tags in the viewer", async () => {
    const updateAsset = vi.fn(makeClient().updateAsset);
    render(<AppShell client={makeClient({ updateAsset })} surface="web" />);
    fireEvent.click(await screen.findByTitle("IMG_1.jpg"));
    expect(await screen.findByText("f/2.8 · 1/250 s · ISO 400")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "4 stars" }));
    expect(updateAsset).toHaveBeenCalledWith("a1", { rating: 4 });
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "4 stars" }).getAttribute("aria-pressed")).toBe(
        "true",
      ),
    );

    // Rating keys are ignored while the previous rating is still saving (slow CI machines).
    await waitFor(() => {
      fireEvent.keyDown(window, { key: "2" });
      expect(updateAsset).toHaveBeenLastCalledWith("a1", { rating: 2 });
    });
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "2 stars" }).getAttribute("aria-pressed")).toBe(
        "true",
      ),
    );

    fireEvent.change(screen.getByRole("combobox", { name: "New tag" }), {
      target: { value: "beach" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Add" }));
    expect(updateAsset).toHaveBeenLastCalledWith("a1", { tags: ["family", "beach"] });
    expect(await screen.findByRole("button", { name: "Remove tag beach" })).toBeTruthy();
  });

  it("selects several items and applies bulk actions", async () => {
    const bulkUpdateAssets = vi.fn(makeClient().bulkUpdateAssets);
    const createAlbum = vi.fn(makeClient().createAlbum);
    const autoDevelop = vi.fn(makeClient().autoDevelop);
    const getJob = vi.fn(async (id: string) => ({
      ...queuedJob,
      id,
      job_type: "auto_develop",
      status: "succeeded" as const,
      result: { developed: 1, skipped: 0, errors: 0 },
    }));
    render(
      <AppShell
        client={makeClient({ bulkUpdateAssets, createAlbum, autoDevelop, getJob })}
        surface="web"
      />,
    );
    fireEvent.click(await screen.findByRole("checkbox", { name: "Select IMG_1.jpg" }));
    // While selecting, clicking a tile toggles it instead of opening the viewer.
    fireEvent.click(screen.getByTitle("IMG_2.jpg"));
    const bar = screen.getByRole("toolbar", { name: "Selection" });
    expect(within(bar).getByText("2 selected")).toBeTruthy();

    fireEvent.change(within(bar).getByRole("combobox", { name: "Rate selection" }), {
      target: { value: "5" },
    });
    expect(bulkUpdateAssets).toHaveBeenCalledWith({ asset_ids: ["a1", "a2"], rating: 5 });
    expect(await screen.findByText(/Rated 2 item\(s\) 5★/)).toBeTruthy();

    fireEvent.change(within(bar).getByRole("combobox", { name: "Album for selection" }), {
      target: { value: "Summer" },
    });
    fireEvent.click(within(bar).getByRole("button", { name: "Add to album" }));
    expect(createAlbum).toHaveBeenCalledWith({ name: "Summer", asset_ids: ["a1", "a2"] });
    expect(await screen.findByText(/Created album “Summer”/)).toBeTruthy();
    expect(screen.queryByRole("dialog")).toBeNull();

    fireEvent.click(within(bar).getByRole("button", { name: "Auto develop" }));
    expect(autoDevelop).toHaveBeenCalledWith(["a1", "a2"]);
    expect(
      await screen.findByText(
        "Auto-developing 1 photo(s) on the PC (1 skipped: already edited or not photos)",
      ),
    ).toBeTruthy();
    // The notice follows the job and reports when the PC has finished.
    expect(
      await screen.findByText("Auto-developed 1 photo(s)", {}, { timeout: 4000 }),
    ).toBeTruthy();
    expect(getJob).toHaveBeenCalledWith(queuedJob.id);
  });

  it("shows the developed version in tiles and the viewer, with the original on demand", async () => {
    const developed = asset(1, {
      preview_url: "/api/v1/assets/a1/preview?v=big",
      edit_session_id: "s1",
      edit_thumbnail_url: "/api/v1/edit-sessions/s1/thumbnail?v=t",
      edit_preview_url: "/api/v1/edit-sessions/s1/preview?v=p",
    });
    render(
      <AppShell
        client={makeClient({
          listAssets: vi.fn(async () => ({ items: [developed], total: 1, next_cursor: null })),
        })}
        surface="web"
      />,
    );
    const tile = await screen.findByTitle("IMG_1.jpg");
    expect(within(tile).getByText("Edited")).toBeTruthy();
    expect(within(tile).getByRole("img").getAttribute("src")).toBe(
      "/api/v1/edit-sessions/s1/thumbnail?v=t",
    );

    fireEvent.click(tile);
    fireEvent.click(tile);
    const dialog = await screen.findByRole("dialog", { name: "IMG_1.jpg" });
    const img = () => within(dialog).getByRole("img", { name: "IMG_1.jpg" });
    expect(img().getAttribute("src")).toBe("/api/v1/edit-sessions/s1/preview?v=p");
    fireEvent.click(within(dialog).getByRole("button", { name: "Edited" }));
    expect(img().getAttribute("src")).toBe("/api/v1/assets/a1/preview?v=big");
    fireEvent.keyDown(window, { key: "\\" });
    expect(img().getAttribute("src")).toBe("/api/v1/edit-sessions/s1/preview?v=p");
  });

  it("shows RAW+JPG badge on paired shots and loads the larger preview in the viewer", async () => {
    const paired = asset(1, {
      display_name: "IMG_1.JPG",
      has_raw: true,
      is_paired: true,
      thumbnail_url: "/api/v1/assets/a1/thumbnail?v=thumb",
      preview_url: "/api/v1/assets/a1/preview?v=big",
    });
    render(
      <AppShell
        client={makeClient({
          listAssets: vi.fn(async () => ({ items: [paired], total: 1, next_cursor: null })),
        })}
        surface="web"
      />,
    );
    const tile = await screen.findByTitle("IMG_1.JPG");
    expect(within(tile).getByText("RAW+JPG")).toBeTruthy();

    // First click selects for inspector; second opens the large viewer.
    fireEvent.click(tile);
    const inspector = screen.getByRole("complementary", { name: "Details" });
    expect(await within(inspector).findByText("RAW+JPG")).toBeTruthy();

    fireEvent.click(tile);
    const dialog = await screen.findByRole("dialog", { name: "IMG_1.JPG" });
    const img = within(dialog).getByRole("img", { name: "IMG_1.JPG" }) as HTMLImageElement;
    expect(img.getAttribute("src")).toBe("/api/v1/assets/a1/preview?v=big");
  });

  it("toggles Smart search on a query and queues re-indexing from Sources", async () => {
    const semanticSearch = vi.fn<FotoMindClient["semanticSearch"]>(async () => ({
      items: [{ asset: asset(1), score: 0.22, match: "semantic" }],
      total: 1,
      model_id: "onnx-community/siglip2-base-patch16-224-ONNX",
      semantic_used: true,
      parsed: {
        semantic_query: "tramonto",
        min_rating: 4,
        place: "Rome",
        provider: "openai_compat",
        model: "gpt-4o-mini",
      },
    }));
    const triggerReindex = vi.fn<FotoMindClient["triggerReindex"]>(async () => ({
      ...queuedJob,
      job_type: "embed_library",
      storage_root_id: null,
    }));
    const listAssets = vi.fn(makeClient().listAssets);
    render(
      <AppShell
        client={makeClient({ listAssets, semanticSearch, triggerReindex })}
        surface="web"
      />,
    );
    await screen.findByTitle("IMG_1.jpg");

    fireEvent.change(screen.getByRole("searchbox", { name: "Search" }), {
      target: { value: "tramonto a Roma" },
    });
    // Smart search is ON by default.
    await waitFor(() =>
      expect(semanticSearch).toHaveBeenCalledWith(
        expect.objectContaining({ q: "tramonto a Roma", mode: "hybrid" }),
      ),
    );
    const banner = await screen.findByRole("status");
    expect(within(banner).getByText(/visual \+ keywords/i)).toBeTruthy();
    expect(within(banner).getByText("4+ ★")).toBeTruthy();
    expect(within(banner).getByText("Rome")).toBeTruthy();

    // Clicking Smart search toggles it off to exact keyword search.
    fireEvent.click(screen.getByRole("button", { name: "Smart search" }));
    await waitFor(() =>
      expect(listAssets).toHaveBeenLastCalledWith(
        expect.objectContaining({ q: "tramonto a Roma" }),
      ),
    );

    // Open Sources & trigger Smart search indexing.
    fireEvent.click(screen.getByRole("button", { name: "Sources & jobs" }));
    const indexBtn = await screen.findByRole("button", { name: "Index now" });
    fireEvent.click(indexBtn);
    await waitFor(() => expect(triggerReindex).toHaveBeenCalledWith(false));
  });

  it("groups by day or week and selects a whole section, loading the rest of it", async () => {
    const listAssets = vi.fn<FotoMindClient["listAssets"]>(async (params) =>
      params?.cursor
        ? {
            items: [asset(3), asset(4, { sort_at: "2024-06-01T10:00:00Z" })],
            total: 4,
            next_cursor: null,
          }
        : { items: [asset(1), asset(2)], total: 4, next_cursor: "c2" },
    );
    render(<AppShell client={makeClient({ listAssets })} surface="web" />);
    await screen.findByTitle("IMG_1.jpg");

    fireEvent.change(screen.getByRole("combobox", { name: "Group by" }), {
      target: { value: "week" },
    });
    expect(screen.getByRole("heading", { level: 3, name: /2024/ })).toBeTruthy();
    expect(screen.getByRole("heading", { level: 4, name: /2024/ })).toBeTruthy();
    expect(screen.getByRole("button", { name: /^CW 28 · / })).toBeTruthy();
    expect(localStorage.getItem("fotomind.groupBy")).toBe("week");
    fireEvent.change(screen.getByRole("combobox", { name: "Group by" }), {
      target: { value: "day" },
    });
    const sectionSelects = () => screen.getAllByRole("checkbox", { name: /^Select all in / });
    // Year › month › day.
    expect(sectionSelects()).toHaveLength(3);

    // The only loaded day may continue on the next page: selecting it pages in the rest.
    fireEvent.click(sectionSelects()[2]!);
    const bar = await screen.findByRole("toolbar", { name: "Selection" });
    expect(await within(bar).findByText("3 selected")).toBeTruthy();
    expect(listAssets).toHaveBeenLastCalledWith(expect.objectContaining({ cursor: "c2" }));
    // Now also a June month and day.
    expect(sectionSelects()).toHaveLength(5);

    // The whole year, then ticked again to clear it.
    fireEvent.click(sectionSelects()[0]!);
    expect(await within(bar).findByText("4 selected")).toBeTruthy();
    fireEvent.click(sectionSelects()[0]!);
    expect(screen.queryByRole("toolbar", { name: "Selection" })).toBeNull();

    // Collapsing the year hides everything under it.
    fireEvent.click(screen.getByRole("button", { name: "2024", expanded: true }));
    expect(sectionSelects()).toHaveLength(1);
    expect(screen.queryByTitle("IMG_1.jpg")).toBeNull();
  });

  it("edits info on a selection: shifts the date and sets a place", async () => {
    const bulkUpdateAssets = vi.fn(makeClient().bulkUpdateAssets);
    render(<AppShell client={makeClient({ bulkUpdateAssets })} surface="web" />);
    fireEvent.click(await screen.findByRole("checkbox", { name: "Select IMG_1.jpg" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "Select IMG_2.jpg" }));
    fireEvent.click(screen.getByRole("button", { name: /Edit info/ }));
    const dialog = screen.getByRole("dialog", { name: "Edit info" });

    // Nothing ticked yet: the editor refuses to submit.
    fireEvent.click(within(dialog).getByRole("button", { name: "Apply to 2 items" }));
    expect(await within(dialog).findByText("Tick at least one thing to change.")).toBeTruthy();

    fireEvent.click(within(dialog).getByRole("checkbox", { name: "Date taken" }));
    fireEvent.change(within(dialog).getByRole("spinbutton", { name: "Shift hours" }), {
      target: { value: "2" },
    });
    fireEvent.change(within(dialog).getByRole("combobox", { name: "Shift direction" }), {
      target: { value: "-1" },
    });
    fireEvent.click(within(dialog).getByRole("checkbox", { name: "Location" }));
    fireEvent.change(within(dialog).getByRole("searchbox", { name: "Search places" }), {
      target: { value: "Rome" },
    });
    fireEvent.click(await within(dialog).findByRole("button", { name: /Rome, Italy/ }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Apply to 2 items" }));

    await waitFor(() =>
      expect(bulkUpdateAssets).toHaveBeenCalledWith({
        asset_ids: ["a1", "a2"],
        metadata: {
          shift_seconds: -7200,
          location: { latitude: 41.89, longitude: 12.48, label: "Rome, Italy" },
        },
      }),
    );
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("shows the location in the inspector and opens the map from it", async () => {
    const located = makeClient();
    const getAsset: FotoMindClient["getAsset"] = async (id) => ({
      ...(await located.getAsset(id)),
      location: { latitude: 41.89, longitude: 12.48, source: "file", label: null, tag: null },
      location_near: "Rome, Italy",
      edited_fields: ["captured_at"],
    });
    render(<AppShell client={makeClient({ getAsset })} surface="web" />);
    fireEvent.click(await screen.findByTitle("IMG_1.jpg"));
    const inspector = await screen.findByRole("complementary", { name: "Details" });
    expect(await within(inspector).findByText(/Near Rome, Italy/)).toBeTruthy();
    expect(within(inspector).getByText("GPS")).toBeTruthy();
    expect(within(inspector).getAllByText("edited").length).toBe(1);
    fireEvent.click(within(inspector).getByRole("button", { name: "Show on map" }));
    expect(await screen.findByRole("heading", { name: "Map" })).toBeTruthy();
  });

  it("shows the map and confirms a place suggested from a tag", async () => {
    const decideTagPlace = vi.fn(makeClient().decideTagPlace);
    const mapAssets = vi.fn(makeClient().mapAssets);
    render(<AppShell client={makeClient({ decideTagPlace, mapAssets })} surface="web" />);
    fireEvent.click(await screen.findByRole("button", { name: /^Map/ }));
    expect(await screen.findByRole("heading", { name: "Map" })).toBeTruthy();
    expect(screen.getByRole("application", { name: "Photo map" })).toBeTruthy();
    await waitFor(() => expect(mapAssets).toHaveBeenCalled());

    const suggestions = await screen.findByRole("list", { name: "Suggested places" });
    expect(within(suggestions).getByText("Rome, Italy")).toBeTruthy();
    fireEvent.click(within(suggestions).getByRole("button", { name: "Confirm rome as a place" }));
    await waitFor(() =>
      expect(decideTagPlace).toHaveBeenCalledWith({
        tag: "rome",
        status: "confirmed",
        place: {
          label: "Rome, Italy",
          kind: "city",
          latitude: 41.89,
          longitude: 12.48,
        },
      }),
    );
    const confirmed = await screen.findByRole("list", { name: "Confirmed places" });
    expect(within(confirmed).getByText("rome")).toBeTruthy();
  });

  it("lists albums and opens one", async () => {
    const listAssets = vi.fn(makeClient().listAssets);
    render(<AppShell client={makeClient({ listAssets })} surface="web" />);
    fireEvent.click(await screen.findByRole("button", { name: "Albums" }));
    const main = screen.getByRole("main");
    fireEvent.click(await within(main).findByRole("button", { name: /Rome/ }));
    expect(await screen.findByRole("heading", { name: "Rome" })).toBeTruthy();
    await waitFor(() =>
      expect(listAssets).toHaveBeenLastCalledWith(expect.objectContaining({ album_id: "al1" })),
    );
    fireEvent.click(screen.getByRole("button", { name: "All albums" }));
    expect(await within(main).findByRole("button", { name: /Rome/ })).toBeTruthy();

    // Collections in the sidebar open an album directly.
    const nav = screen.getByRole("navigation", { name: "Sections" });
    fireEvent.click(within(nav).getByRole("button", { name: "Rome" }));
    expect(await screen.findByRole("heading", { name: "Rome" })).toBeTruthy();
  });

  it("filters by media type from the sidebar and shows counts in the status bar", async () => {
    const listAssets = vi.fn(makeClient().listAssets);
    render(<AppShell client={makeClient({ listAssets })} surface="web" />);
    expect(await screen.findByText("2 items (1 photo, 1 video)")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Videos" }));
    expect(await screen.findByRole("heading", { name: "Videos" })).toBeTruthy();
    await waitFor(() =>
      expect(listAssets).toHaveBeenLastCalledWith(expect.objectContaining({ asset_type: "video" })),
    );
  });

  it("toggles the theme and focuses search with Ctrl+K", async () => {
    render(<AppShell client={makeClient()} surface="web" />);
    await screen.findByAltText("IMG_1.jpg");
    expect(document.documentElement.dataset.theme).toBe("dark");
    fireEvent.click(screen.getByRole("button", { name: "Switch to light theme" }));
    expect(document.documentElement.dataset.theme).toBe("light");
    fireEvent.click(screen.getByRole("button", { name: "Switch to dark theme" }));
    expect(document.documentElement.dataset.theme).toBe("dark");

    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    expect(document.activeElement).toBe(screen.getByRole("searchbox", { name: "Search" }));
  });

  it("develops a photo: commits edits as history steps, renders and undoes", async () => {
    const addEditStep = vi.fn(makeClient().addEditStep);
    const requestEditPreview = vi.fn<FotoMindClient["requestEditPreview"]>(async () => ({
      session: editSession(),
      job: { ...queuedJob, id: "j9", job_type: "render_edit" },
    }));
    const getEditSession = vi.fn(async () =>
      editSession({
        head_seq: 1,
        can_undo: true,
        preview_url: "/api/v1/edit-sessions/s1/preview?v=k1",
        preview_current: true,
      }),
    );
    const undoEdit = vi.fn(makeClient().undoEdit);
    render(
      <AppShell
        client={makeClient({ addEditStep, requestEditPreview, getEditSession, undoEdit })}
        surface="web"
      />,
    );
    fireEvent.click(await screen.findByAltText("IMG_1.jpg"));
    const details = await screen.findByRole("complementary", { name: "Details" });
    fireEvent.click(await within(details).findByRole("button", { name: "Develop" }));
    expect(await screen.findByRole("heading", { name: "IMG_1.jpg" })).toBeTruthy();

    fireEvent.change(screen.getByRole("spinbutton", { name: "Exposure value" }), {
      target: { value: "0.5" },
    });
    await waitFor(() => expect(addEditStep).toHaveBeenCalled());
    const settings: DevelopSettings = addEditStep.mock.calls[0]![1];
    expect(settings).toEqual({ ...ORIGINAL_SETTINGS, exposure: 0.5 });
    await waitFor(() => expect(requestEditPreview).toHaveBeenCalledWith("s1"));
    await waitFor(
      () =>
        expect(screen.getByRole("img", { name: "IMG_1.jpg" }).getAttribute("src")).toContain(
          "/edit-sessions/s1/preview",
        ),
      { timeout: 3000 },
    );

    const preview = screen.getByRole("img", { name: "IMG_1.jpg" });
    fireEvent.doubleClick(preview);
    expect(preview.style.transform).toContain("scale(2)");
    fireEvent.click(screen.getByRole("button", { name: "Fit" }));
    expect(preview.style.transform).toContain("scale(1)");
    expect(screen.queryByRole("button", { name: "Fit" })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    await waitFor(() => expect(undoEdit).toHaveBeenCalledWith("s1"));

    const workspaces = screen.getByRole("navigation", { name: "Workspaces" });
    expect(
      within(workspaces).getByRole("button", { name: "Develop" }).getAttribute("aria-current"),
    ).toBe("page");
    fireEvent.click(within(workspaces).getByRole("button", { name: "Library" }));
    expect(await screen.findByRole("heading", { name: "All media" })).toBeTruthy();
  });

  it("applies Auto to the current edit as one undoable step", async () => {
    const addEditStep = vi.fn(makeClient().addEditStep);
    const getJob: FotoMindClient["getJob"] = async (id) => ({
      ...queuedJob,
      id,
      job_type: "analyse_edit",
      status: "succeeded",
      result: { settings: { exposure: 0.8, vibrance: 12, white_balance: "as_shot" } },
    });
    render(<AppShell client={makeClient({ addEditStep, getJob })} surface="web" />);
    fireEvent.click(await screen.findByAltText("IMG_1.jpg"));
    const details = await screen.findByRole("complementary", { name: "Details" });
    fireEvent.click(await within(details).findByRole("button", { name: "Develop" }));
    expect(await screen.findByRole("heading", { name: "IMG_1.jpg" })).toBeTruthy();

    const bw = screen.getByRole("region", { name: "Black & white" });
    fireEvent.click(within(bw).getByRole("button", { name: /Black & white/ }));
    fireEvent.click(within(bw).getByRole("checkbox"));
    fireEvent.click(screen.getByRole("button", { name: "Auto" }));

    await waitFor(() =>
      expect(addEditStep).toHaveBeenCalledWith(
        "s1",
        expect.objectContaining({ exposure: 0.8, vibrance: 12, monochrome: true }),
        "Auto",
      ),
    );
    await waitFor(() =>
      expect(
        (screen.getByRole("spinbutton", { name: "Exposure value" }) as HTMLInputElement).value,
      ).toBe("0.8"),
    );
  });

  it("opens the photo selected in the library from the Develop tab", async () => {
    const listAssets: FotoMindClient["listAssets"] = async () => ({
      items: [asset(1), asset(3)],
      total: 2,
      next_cursor: null,
    });
    render(<AppShell client={makeClient({ listAssets })} surface="web" />);
    fireEvent.click(await screen.findByAltText("IMG_1.jpg"));
    const details = await screen.findByRole("complementary", { name: "Details" });
    fireEvent.click(await within(details).findByRole("button", { name: "Develop" }));
    expect(await screen.findByRole("heading", { name: "IMG_1.jpg" })).toBeTruthy();

    const workspaces = screen.getByRole("navigation", { name: "Workspaces" });
    fireEvent.click(
      within(screen.getByRole("main")).getAllByRole("button", { name: "Library" })[0]!,
    );
    fireEvent.click(await screen.findByAltText("IMG_3.jpg"));
    fireEvent.click(within(workspaces).getByRole("button", { name: "Develop" }));
    expect(await screen.findByRole("heading", { name: "IMG_3.jpg" })).toBeTruthy();

    // Nothing selected: the tab goes back to the last developed photo.
    fireEvent.click(within(workspaces).getByRole("button", { name: "Library" }));
    await screen.findByAltText("IMG_1.jpg");
    fireEvent.click(within(workspaces).getByRole("button", { name: "Develop" }));
    expect(await screen.findByRole("heading", { name: "IMG_3.jpg" })).toBeTruthy();
  });

  it("uses the classic develop tools: black & white mixer, colour wheels, tone curve and detail", async () => {
    const addEditStep = vi.fn(makeClient().addEditStep);
    render(<AppShell client={makeClient({ addEditStep })} surface="web" />);
    fireEvent.click(await screen.findByAltText("IMG_1.jpg"));
    const details = await screen.findByRole("complementary", { name: "Details" });
    fireEvent.click(await within(details).findByRole("button", { name: "Develop" }));
    expect(await screen.findByRole("heading", { name: "IMG_1.jpg" })).toBeTruthy();

    const bw = screen.getByRole("region", { name: "Black & white" });
    fireEvent.click(within(bw).getByRole("button", { name: /Black & white/ }));
    fireEvent.click(within(bw).getByRole("checkbox"));
    fireEvent.click(within(bw).getByRole("button", { name: "Red filter" }));
    expect(
      within(bw).getByRole("button", { name: "Red filter" }).getAttribute("aria-pressed"),
    ).toBe("true");
    expect(within(bw).getByRole("slider", { name: "Red" }).getAttribute("aria-valuenow")).toBe(
      "40",
    );
    fireEvent.keyDown(within(bw).getByRole("slider", { name: "Blue" }), { key: "ArrowUp" });
    expect(
      within(bw).getByRole("button", { name: "Red filter" }).getAttribute("aria-pressed"),
    ).toBe("false");
    expect(within(bw).getByRole("button", { name: "Target on photo" })).toBeTruthy();

    const grading = screen.getByRole("region", { name: "Colour grading" });
    fireEvent.click(within(grading).getByRole("button", { name: /Colour grading/ }));
    const shadows = within(grading).getByRole("slider", { name: "Shadows colour" });
    fireEvent.keyDown(shadows, { key: "ArrowUp", shiftKey: true });
    fireEvent.keyDown(shadows, { key: "ArrowRight", shiftKey: true });

    const curve = screen.getByRole("region", { name: "Tone curve" });
    fireEvent.click(within(curve).getByRole("button", { name: /Tone curve/ }));
    fireEvent.click(within(curve).getByRole("button", { name: "Medium contrast" }));
    fireEvent.keyDown(within(curve).getByRole("slider", { name: "Curve point 2" }), {
      key: "ArrowDown",
    });

    const detail = screen.getByRole("region", { name: "Detail" });
    fireEvent.click(within(detail).getByRole("button", { name: /Detail/ }));
    fireEvent.change(within(detail).getByRole("spinbutton", { name: "Sharpening value" }), {
      target: { value: "40" },
    });

    await waitFor(() => expect(addEditStep).toHaveBeenCalled());
    const settings: DevelopSettings = addEditStep.mock.calls.at(-1)![1];
    expect(settings.monochrome).toBe(true);
    expect(settings.bw_mix).toMatchObject({ red: 40, blue: -49 });
    expect(settings.color_grading?.shadows).toEqual({ hue: 10, saturation: 10 });
    expect(settings.tone_curve?.rgb).toEqual([
      [0, 0],
      [0.25, 0.2],
      [0.75, 0.79],
      [1, 1],
    ]);
    expect(settings.sharpen_amount).toBe(40);
    expect(settings.sharpen_radius).toBe(1);
  });

  it("edits a root's exclusion rules", async () => {
    const updateRoot = vi.fn(makeClient().updateRoot);
    render(<AppShell client={makeClient({ updateRoot })} surface="web" />);
    fireEvent.click(await screen.findByRole("button", { name: "Sources & jobs" }));
    fireEvent.click(await screen.findByRole("button", { name: /None/ }));
    fireEvent.change(screen.getByRole("textbox", { name: /Skip these folders/ }), {
      target: { value: "@eaDir\n\n Private/2019* " },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save exclusions" }));
    await waitFor(() =>
      expect(updateRoot).toHaveBeenCalledWith("r1", {
        exclude_patterns: ["@eaDir", "Private/2019*"],
      }),
    );
  });
});
