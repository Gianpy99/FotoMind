import type { components } from "./schema";

type Schemas = components["schemas"];

export type HealthResponse = Schemas["HealthResponse"];
export type SystemStatus = Schemas["SystemStatusResponse"];
export type CurrentUser = Schemas["CurrentUser"];
export type AssetSummary = Schemas["AssetSummary"];
export type AssetDetail = Schemas["AssetDetail"];
export type AssetPage = Schemas["AssetPage"];
export type MediaFile = Schemas["MediaFileOut"];
export type StorageRoot = Schemas["StorageRootOut"];
export type Job = Schemas["JobOut"];
export type Album = Schemas["AlbumOut"];
export type AlbumRef = Schemas["AlbumRef"];
export type LibraryFacets = Schemas["LibraryFacets"];
export type FacetValue = Schemas["FacetValue"];
/** Request bodies: fields with a server-side default may be omitted. */
type WithOptional<T, K extends keyof T> = Omit<T, K> & Partial<Pick<T, K>>;
/** Catalogue-only edits; omitted fields are unchanged and "" clears a text field. */
export type MetadataEdit = WithOptional<Schemas["MetadataEdit"], "clear_location" | "revert">;
export type EditableField = Schemas["MetadataEdit"]["revert"][number];
export type AssetUpdate = Omit<Schemas["AssetUpdate"], "metadata"> & {
  metadata?: MetadataEdit | null;
};
export type BulkAssetUpdate = Omit<
  WithOptional<Schemas["BulkAssetUpdate"], "add_tags" | "remove_tags">,
  "metadata"
> & { metadata?: MetadataEdit | null };
export type BulkResult = Schemas["BulkResult"];
export type Location = Schemas["LocationOut"];
export type Place = Schemas["PlaceOut"];
export type TagPlaces = Schemas["TagPlaces"];
export type TagPlaceSuggestion = Schemas["TagPlaceSuggestion"];
export type TagPlace = Schemas["TagPlaceOut"];
export type TagPlaceDecision = Omit<Schemas["TagPlaceDecision"], "place"> & {
  place?: WithOptional<Schemas["TagPlaceIn"], "kind"> | null;
};
export type MapPoint = Schemas["MapPoint"];
export type MapPoints = Schemas["MapPoints"];
export type SearchStatus = Schemas["SearchStatus"];
export type SemanticSearchHit = Schemas["SemanticSearchHit"];
export type SemanticSearchPage = Schemas["SemanticSearchPage"];
export type ParsedSearchQuery = Schemas["ParsedSearchQuery"];
export type AlbumCreate = WithOptional<Schemas["AlbumCreate"], "asset_ids">;
export type AlbumUpdate = Schemas["AlbumUpdate"];
export type StorageRootUpdate = Schemas["StorageRootUpdate"];
/** EPIC 6 Develop: engine-agnostic recipe, versions with history, previews and exports. */
export type DevelopSettings = Schemas["DevelopSettings"];
export type Crop = Schemas["Crop"];
export type EditSession = Schemas["EditSessionOut"];
export type EditStep = Schemas["EditStepOut"];
export type EditExport = Schemas["EditExportOut"];
export type DevelopEngine = Schemas["EngineOut"];
export type DevelopEngineId = Schemas["SessionCreate"]["engine"];
export type PreviewQueued = Schemas["PreviewQueued"];
export type AutoDevelopQueued = Schemas["AutoDevelopQueued"];
export type AutoSettingsQueued = Schemas["AutoSettingsQueued"];
export type EditSessionCreate = Partial<Schemas["SessionCreate"]>;
export type EditSessionUpdate = Schemas["SessionUpdate"];
export type ExportCreate = WithOptional<
  Schemas["ExportCreate"],
  "format" | "bit_depth" | "quality"
>;
export type AssetType = AssetSummary["asset_type"];
export type Availability = AssetSummary["availability"];

export interface ListAssetsParams {
  limit?: number;
  cursor?: string | null;
  asset_type?: AssetType;
  availability?: Availability;
  storage_root_id?: string;
  /** Free text: every term must match the name, title, description, place, camera, lens, file path or a tag. */
  q?: string;
  min_rating?: number;
  /** Repeatable: assets must carry every tag. */
  tag?: string[];
  album_id?: string;
  camera?: string;
  /** Inclusive UTC days, YYYY-MM-DD. */
  date_from?: string;
  date_to?: string;
  /** Only assets with (true) or without (false) a map position. */
  located?: boolean;
  sort?: "newest" | "oldest";
}

/** The library filters (no paging) used by the map. */
export type MapParams = Omit<ListAssetsParams, "limit" | "cursor" | "sort">;

export interface SemanticSearchParams extends Omit<ListAssetsParams, "cursor" | "sort" | "q"> {
  q: string;
  mode?: "hybrid" | "semantic" | "keyword";
  use_ai?: boolean;
}

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

export interface FotoMindClient {
  health(): Promise<HealthResponse>;
  systemStatus(): Promise<SystemStatus>;
  me(): Promise<CurrentUser>;
  listAssets(params?: ListAssetsParams): Promise<AssetPage>;
  getAsset(id: string): Promise<AssetDetail>;
  listRoots(): Promise<StorageRoot[]>;
  scanRoot(id: string): Promise<Job>;
  listJobs(limit?: number): Promise<Job[]>;
  cancelJob(id: string): Promise<Job>;
  updateRoot(id: string, body: StorageRootUpdate): Promise<StorageRoot>;
  facets(): Promise<LibraryFacets>;
  updateAsset(id: string, body: AssetUpdate): Promise<AssetDetail>;
  bulkUpdateAssets(body: BulkAssetUpdate): Promise<BulkResult>;
  listAlbums(): Promise<Album[]>;
  getAlbum(id: string): Promise<Album>;
  createAlbum(body: AlbumCreate): Promise<Album>;
  updateAlbum(id: string, body: AlbumUpdate): Promise<Album>;
  deleteAlbum(id: string): Promise<void>;
  addToAlbum(id: string, assetIds: string[]): Promise<Album>;
  removeFromAlbum(id: string, assetIds: string[]): Promise<Album>;
  searchPlaces(q: string, limit?: number): Promise<Place[]>;
  tagPlaces(): Promise<TagPlaces>;
  decideTagPlace(body: TagPlaceDecision): Promise<TagPlaces>;
  mapAssets(params?: MapParams): Promise<MapPoints>;
  searchStatus(): Promise<SearchStatus>;
  triggerReindex(force?: boolean): Promise<Job>;
  triggerCaption(force?: boolean): Promise<Job>;
  semanticSearch(params: SemanticSearchParams): Promise<SemanticSearchPage>;
  getJob(id: string): Promise<Job>;
  developEngines(): Promise<DevelopEngine[]>;
  listEditSessions(assetId: string): Promise<EditSession[]>;
  createEditSession(assetId: string, body?: EditSessionCreate): Promise<EditSession>;
  getEditSession(id: string): Promise<EditSession>;
  updateEditSession(id: string, body: EditSessionUpdate): Promise<EditSession>;
  deleteEditSession(id: string): Promise<void>;
  /** Record new settings as a history step (no-op when nothing changed). */
  addEditStep(id: string, settings: DevelopSettings, label?: string): Promise<EditSession>;
  undoEdit(id: string): Promise<EditSession>;
  redoEdit(id: string): Promise<EditSession>;
  resetEdit(id: string): Promise<EditSession>;
  setEditHead(id: string, seq: number): Promise<EditSession>;
  /** Queue a preview render on the PC worker; `job` is null when the preview is current. */
  requestEditPreview(id: string, maxPx?: number): Promise<PreviewQueued>;
  /** Queue an "Auto" starting edit for the photos among `assetIds` that have no edits yet. */
  autoDevelop(assetIds: string[]): Promise<AutoDevelopQueued>;
  /** Analyse one photo on the PC; when the job succeeds `result.settings` holds the auto values. */
  autoSettings(assetId: string): Promise<AutoSettingsQueued>;
  createExport(body: ExportCreate): Promise<Job>;
  listExports(params?: {
    asset_id?: string;
    session_id?: string;
    limit?: number;
  }): Promise<EditExport[]>;
  /** Absolute (or origin-relative) URL for an API-relative path such as a thumbnail_url. */
  url(path: string): string;
}

/**
 * @param baseUrl "" for the web UI (same origin as the API), or an absolute URL for the
 *   desktop shell / local development against another host.
 */
export function createClient(baseUrl = "", fetchImpl: typeof fetch = fetch): FotoMindClient {
  const root = baseUrl.replace(/\/+$/, "");

  async function request<T>(
    method: "GET" | "POST" | "PATCH" | "PUT" | "DELETE",
    path: string,
    body?: unknown,
  ): Promise<T> {
    const headers: Record<string, string> = { Accept: "application/json" };
    if (body !== undefined) headers["Content-Type"] = "application/json";
    // Portal auth is cookie/basic-auth based at the proxy, so send credentials.
    const resp = await fetchImpl(`${root}${path}`, {
      method,
      credentials: "include",
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    if (!resp.ok) {
      let detail = `${path} failed with HTTP ${resp.status}`;
      try {
        const body = (await resp.json()) as { detail?: unknown };
        if (typeof body.detail === "string") detail = body.detail;
      } catch {
        // Non-JSON error body: keep the generic message.
      }
      throw new ApiError(resp.status, detail);
    }
    if (resp.status === 204) return undefined as T;
    return (await resp.json()) as T;
  }

  const get = <T>(path: string) => request<T>("GET", path);
  const post = <T>(path: string, body?: unknown) => request<T>("POST", path, body);
  const patch = <T>(path: string, body: unknown) => request<T>("PATCH", path, body);
  const id = encodeURIComponent;

  function query(params: object): string {
    const search = new URLSearchParams();
    for (const [key, value] of Object.entries(params)) {
      for (const item of Array.isArray(value) ? value : [value]) {
        if (item !== undefined && item !== null && item !== "") search.append(key, String(item));
      }
    }
    const text = search.toString();
    return text ? `?${text}` : "";
  }

  return {
    health: () => get<HealthResponse>("/api/v1/health"),
    systemStatus: () => get<SystemStatus>("/api/v1/system/status"),
    me: () => get<CurrentUser>("/api/v1/me"),
    listAssets: (params = {}) => get<AssetPage>(`/api/v1/assets${query(params)}`),
    getAsset: (id) => get<AssetDetail>(`/api/v1/assets/${encodeURIComponent(id)}`),
    listRoots: () => get<StorageRoot[]>("/api/v1/storage-roots"),
    scanRoot: (id) => post<Job>(`/api/v1/storage-roots/${encodeURIComponent(id)}/scan`),
    listJobs: (limit = 20) => get<Job[]>(`/api/v1/jobs${query({ limit })}`),
    cancelJob: (jobId) => post<Job>(`/api/v1/jobs/${id(jobId)}/cancel`),
    updateRoot: (rootId, body) => patch<StorageRoot>(`/api/v1/storage-roots/${id(rootId)}`, body),
    facets: () => get<LibraryFacets>("/api/v1/library/facets"),
    updateAsset: (assetId, body) => patch<AssetDetail>(`/api/v1/assets/${id(assetId)}`, body),
    bulkUpdateAssets: (body) => post<BulkResult>("/api/v1/assets/bulk", body),
    listAlbums: () => get<Album[]>("/api/v1/albums"),
    getAlbum: (albumId) => get<Album>(`/api/v1/albums/${id(albumId)}`),
    createAlbum: (body) => post<Album>("/api/v1/albums", body),
    updateAlbum: (albumId, body) => patch<Album>(`/api/v1/albums/${id(albumId)}`, body),
    deleteAlbum: (albumId) => request<void>("DELETE", `/api/v1/albums/${id(albumId)}`),
    addToAlbum: (albumId, assetIds) =>
      post<Album>(`/api/v1/albums/${id(albumId)}/assets`, { asset_ids: assetIds }),
    removeFromAlbum: (albumId, assetIds) =>
      post<Album>(`/api/v1/albums/${id(albumId)}/assets/remove`, { asset_ids: assetIds }),
    searchPlaces: (q, limit = 10) => get<Place[]>(`/api/v1/places/search${query({ q, limit })}`),
    tagPlaces: () => get<TagPlaces>("/api/v1/places/tags"),
    decideTagPlace: (body) => request<TagPlaces>("PUT", "/api/v1/places/tags", body),
    mapAssets: (params = {}) => get<MapPoints>(`/api/v1/map/assets${query(params)}`),
    searchStatus: () => get<SearchStatus>("/api/v1/search/status"),
    triggerReindex: (force = false) => post<Job>("/api/v1/search/reindex", { force }),
    triggerCaption: (force = false) => post<Job>("/api/v1/search/caption", { force }),
    semanticSearch: (params) => get<SemanticSearchPage>(`/api/v1/search/semantic${query(params)}`),
    getJob: (jobId) => get<Job>(`/api/v1/jobs/${id(jobId)}`),
    developEngines: () => get<DevelopEngine[]>("/api/v1/develop/engines"),
    listEditSessions: (assetId) =>
      get<EditSession[]>(`/api/v1/assets/${id(assetId)}/edit-sessions`),
    createEditSession: (assetId, body = {}) =>
      post<EditSession>(`/api/v1/assets/${id(assetId)}/edit-sessions`, body),
    getEditSession: (sessionId) => get<EditSession>(`/api/v1/edit-sessions/${id(sessionId)}`),
    updateEditSession: (sessionId, body) =>
      patch<EditSession>(`/api/v1/edit-sessions/${id(sessionId)}`, body),
    deleteEditSession: (sessionId) =>
      request<void>("DELETE", `/api/v1/edit-sessions/${id(sessionId)}`),
    addEditStep: (sessionId, settings, label) =>
      post<EditSession>(`/api/v1/edit-sessions/${id(sessionId)}/steps`, { settings, label }),
    undoEdit: (sessionId) => post<EditSession>(`/api/v1/edit-sessions/${id(sessionId)}/undo`),
    redoEdit: (sessionId) => post<EditSession>(`/api/v1/edit-sessions/${id(sessionId)}/redo`),
    resetEdit: (sessionId) => post<EditSession>(`/api/v1/edit-sessions/${id(sessionId)}/reset`),
    setEditHead: (sessionId, seq) =>
      post<EditSession>(`/api/v1/edit-sessions/${id(sessionId)}/head`, { seq }),
    requestEditPreview: (sessionId, maxPx) =>
      post<PreviewQueued>(
        `/api/v1/edit-sessions/${id(sessionId)}/preview`,
        maxPx === undefined ? {} : { max_px: maxPx },
      ),
    autoDevelop: (assetIds) =>
      post<AutoDevelopQueued>("/api/v1/develop/auto", { asset_ids: assetIds }),
    autoSettings: (assetId) =>
      post<AutoSettingsQueued>(`/api/v1/assets/${id(assetId)}/develop/auto-settings`),
    createExport: (body) => post<Job>("/api/v1/exports", body),
    listExports: (params = {}) => get<EditExport[]>(`/api/v1/exports${query(params)}`),
    url: (path) => `${root}${path}`,
  };
}
