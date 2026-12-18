import {
  useCallback,
  useEffect,
  useMemo,
  useState,
  type CSSProperties,
  type ReactNode,
} from "react";
import {
  ChevronDown,
  ChevronRight,
  CloudOff,
  Film,
  Filter,
  Grid2x2,
  Grid3x3,
  Image as ImageIcon,
  MapPin,
  Maximize2,
  SlidersHorizontal,
  MousePointerClick,
  Pencil,
  Play,
  Sparkles,
  Wand2,
  X,
} from "lucide-react";
import type {
  Album,
  AssetSummary,
  AssetType,
  FotoMindClient,
  Job,
  LibraryFacets,
  ListAssetsParams,
  MetadataEdit,
  ParsedSearchQuery,
} from "@fotomind/api-client";
import { AssetInspector, isTyping, type AssetInspectorProps } from "./AssetInspector";
import { AssetViewer } from "./AssetViewer";
import { MetadataEditor } from "./MetadataEditor";
import { StarDisplay, StarRating } from "./StarRating";
import {
  errorMessage,
  fileFormat,
  formatDuration,
  groupPath,
  isRawFormat,
  yearRange,
  type GroupBy,
} from "./format";

const PAGE_SIZE = 100;
// The bulk endpoint accepts up to 1000 ids per call.
const BULK_CHUNK = 1000;
const TILE_SIZE_KEY = "fotomind.tileSize";
const TILE_SIZES = { min: 110, max: 280, default: 170 };
const AUTO_POLL_MS = 2000;

/** What a finished auto develop job did, for the notice bar. */
export function autoDevelopSummary(job: Job): string {
  if (job.status !== "succeeded") {
    return `Auto develop ${job.status}${job.error ? `: ${job.error}` : ""}`;
  }
  const r = job.result as { developed?: number; skipped?: number; errors?: number };
  const parts = [`Auto-developed ${r.developed ?? 0} photo(s)`];
  if (r.skipped) parts.push(`${r.skipped} skipped`);
  if (r.errors) parts.push(`${r.errors} failed (see the job list)`);
  return parts.join(", ");
}

interface Filters {
  minRating: number;
  tag: string;
  camera: string;
  year: string;
  sort: "newest" | "oldest";
}

const NO_FILTERS: Filters = { minRating: 0, tag: "", camera: "", year: "", sort: "newest" };

interface LibraryState {
  items: AssetSummary[];
  total: number;
  cursor: string | null;
  loading: boolean;
  error: string | null;
}

const EMPTY: LibraryState = { items: [], total: 0, cursor: null, loading: true, error: null };

export interface LibraryViewProps {
  client: FotoMindClient;
  /** Heading shown in the toolbar. */
  heading?: ReactNode;
  /** Restrict the grid to one album (album detail page). */
  albumId?: string;
  /** Restrict the grid to photos or videos. */
  assetType?: AssetType | "all";
  /** Global search text (debounced by the shell). */
  query?: string;
  facets?: LibraryFacets | null;
  albums?: Album[];
  /** Clear the global search too ("Clear filters"). */
  onClearSearch?(): void;
  /** Ratings, tags or album membership changed. */
  onCatalogChanged?(): void;
  onShowOnMap?: AssetInspectorProps["onShowOnMap"];
  /** Open a photo in the Develop workspace. */
  onDevelop?(assetId: string): void;
  /** The photo being inspected or viewed (null when none), e.g. for the Develop tab. */
  onFocusPhoto?(assetId: string | null): void;
}

function storedTileSize(): number {
  try {
    const value = Number(localStorage.getItem(TILE_SIZE_KEY));
    return value >= TILE_SIZES.min && value <= TILE_SIZES.max ? value : TILE_SIZES.default;
  } catch {
    return TILE_SIZES.default;
  }
}

/** A collapsible timeline section; `items` holds everything inside it, nested or not. */
interface Group {
  key: string;
  label: string;
  depth: number;
  items: { asset: AssetSummary; index: number }[];
  children: Group[];
}

const GROUP_BY_KEY = "fotomind.groupBy";
const GROUP_BY_LABELS: Record<GroupBy, string> = { month: "Month", week: "Week", day: "Day" };

function storedGroupBy(): GroupBy {
  try {
    const value = localStorage.getItem(GROUP_BY_KEY);
    return value === "week" || value === "day" ? value : "month";
  } catch {
    return "month";
  }
}

function groupItems(items: AssetSummary[], by: GroupBy): Group[] {
  const roots: Group[] = [];
  items.forEach((asset, index) => {
    let siblings = roots;
    groupPath(asset.sort_at, by).forEach((level, depth) => {
      let group = siblings[siblings.length - 1];
      if (!group || group.key !== level.key) {
        group = { ...level, depth, items: [], children: [] };
        siblings.push(group);
      }
      group.items.push({ asset, index });
      siblings = group.children;
    });
  });
  return roots;
}

export function LibraryView({
  client,
  heading,
  albumId,
  assetType = "all",
  query = "",
  facets = null,
  albums = [],
  onClearSearch,
  onCatalogChanged,
  onShowOnMap,
  onDevelop,
  onFocusPhoto,
}: LibraryViewProps) {
  const [filters, setFilters] = useState<Filters>(NO_FILTERS);
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [state, setState] = useState<LibraryState>(EMPTY);
  const [reload, setReload] = useState(0);
  const [currentId, setCurrentId] = useState<string | null>(null);
  const [openId, setOpenId] = useState<string | null>(null);
  const [selected, setSelected] = useState<ReadonlySet<string>>(new Set());
  const [collapsed, setCollapsed] = useState<ReadonlySet<string>>(new Set());
  const [tileSize, setTileSize] = useState(storedTileSize);
  const [groupBy, setGroupBy] = useState(storedGroupBy);
  const [bulkTag, setBulkTag] = useState("");
  const [bulkAlbum, setBulkAlbum] = useState("");
  const [busy, setBusy] = useState(false);
  const [editingSelection, setEditingSelection] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [autoJob, setAutoJob] = useState<{ id: string; count: number } | null>(null);
  const [smartSearch, setSmartSearch] = useState(true);
  const [searchMeta, setSearchMeta] = useState<{
    semanticUsed: boolean;
    parsed: ParsedSearchQuery;
  } | null>(null);

  const fetchPage = useCallback(
    (cursor: string | null) => {
      const trimmed = query.trim();
      const base: ListAssetsParams = {
        limit: PAGE_SIZE,
        asset_type: assetType === "all" ? undefined : assetType,
        min_rating: filters.minRating || undefined,
        tag: filters.tag ? [filters.tag] : undefined,
        camera: filters.camera || undefined,
        ...(filters.year ? yearRange(filters.year) : {}),
        album_id: albumId,
      };
      if (smartSearch && trimmed && cursor === null) {
        return client
          .semanticSearch({ ...base, q: trimmed, mode: "hybrid", use_ai: true })
          .then((res) => {
            setSearchMeta({ semanticUsed: res.semantic_used, parsed: res.parsed });
            return {
              items: res.items.map((h) => h.asset),
              total: res.total,
              next_cursor: null,
            };
          });
      }
      setSearchMeta(null);
      return client.listAssets({
        ...base,
        cursor,
        q: trimmed || undefined,
        sort: filters.sort,
      });
    },
    [client, filters, albumId, assetType, query, smartSearch],
  );

  useEffect(() => {
    let cancelled = false;
    fetchPage(null)
      .then((page) => {
        if (!cancelled) {
          setState({
            items: page.items,
            total: page.total,
            cursor: page.next_cursor,
            loading: false,
            error: null,
          });
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) setState({ ...EMPTY, loading: false, error: errorMessage(err) });
      });
    return () => {
      cancelled = true;
    };
  }, [fetchPage, reload]);

  const items = state.items;
  const indexOf = useCallback((id: string | null) => items.findIndex((a) => a.id === id), [items]);
  const current = items.find((a) => a.id === currentId) ?? null;
  const openIndex = indexOf(openId);
  const openAsset = openIndex >= 0 ? items[openIndex] : undefined;
  const prevAsset = openIndex > 0 ? items[openIndex - 1] : undefined;
  const nextAsset = openIndex >= 0 ? items[openIndex + 1] : undefined;
  const selecting = selected.size > 0;
  const focused = openAsset ?? current;
  const focusedPhoto = focused?.asset_type === "photo" ? focused.id : null;

  useEffect(() => {
    onFocusPhoto?.(focusedPhoto);
  }, [onFocusPhoto, focusedPhoto]);
  useEffect(() => () => onFocusPhoto?.(null), [onFocusPhoto]);

  // Grid keyboard: ←/→ move the inspected item, Esc clears the selection.
  useEffect(() => {
    if (openId !== null) return;
    function onKey(event: KeyboardEvent) {
      if (isTyping(event.target) || event.ctrlKey || event.metaKey || event.altKey) return;
      if (event.key === "Escape" && selected.size > 0) {
        setSelected(new Set());
      } else if (event.key === "ArrowRight" || event.key === "ArrowLeft") {
        if (items.length === 0) return;
        const i = indexOf(currentId);
        const next =
          i < 0
            ? 0
            : Math.min(items.length - 1, Math.max(0, i + (event.key === "ArrowRight" ? 1 : -1)));
        setCurrentId(items[next]?.id ?? null);
        event.preventDefault();
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [openId, items, currentId, indexOf, selected.size]);

  function applyFilters(next: Partial<Filters>) {
    setFilters((f) => ({ ...f, ...next }));
    setState(EMPTY);
    setCurrentId(null);
    setSelected(new Set());
  }

  function clearFilters() {
    onClearSearch?.();
    applyFilters(NO_FILTERS);
  }

  function changeTileSize(size: number) {
    setTileSize(size);
    try {
      localStorage.setItem(TILE_SIZE_KEY, String(size));
    } catch {
      // Not persisted; fine.
    }
  }

  function changeGroupBy(by: GroupBy) {
    setGroupBy(by);
    try {
      localStorage.setItem(GROUP_BY_KEY, by);
    } catch {
      // Not persisted; fine.
    }
  }

  function loadMore() {
    if (!state.cursor) return;
    setState((s) => ({ ...s, loading: true }));
    fetchPage(state.cursor)
      .then((page) =>
        setState((s) => ({
          items: [...s.items, ...page.items],
          total: page.total,
          cursor: page.next_cursor,
          loading: false,
          error: null,
        })),
      )
      .catch((err: unknown) =>
        setState((s) => ({ ...s, loading: false, error: errorMessage(err) })),
      );
  }

  function toggle(id: string) {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  function clickTile(id: string) {
    if (selecting) toggle(id);
    else if (currentId === id) setOpenId(id);
    else setCurrentId(id);
  }

  function toggleGroup(key: string) {
    setCollapsed((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  }

  /** Pages in the rest of a section that continues past the loaded items; returns its new ids. */
  async function loadRestOfGroup(group: Group): Promise<string[]> {
    const ids: string[] = [];
    let cursor = state.cursor;
    while (cursor) {
      const page = await fetchPage(cursor);
      cursor = page.next_cursor;
      setState((s) => ({
        items: [...s.items, ...page.items],
        total: page.total,
        cursor: page.next_cursor,
        loading: false,
        error: null,
      }));
      const inGroup = page.items.filter(
        (a) => groupPath(a.sort_at, groupBy)[group.depth]?.key === group.key,
      );
      ids.push(...inGroup.map((a) => a.id));
      if (inGroup.length < page.items.length) break;
    }
    return ids;
  }

  async function toggleGroupSelection(group: Group, more: boolean) {
    const ids = group.items.map(({ asset }) => asset.id);
    if (!more && ids.every((id) => selected.has(id))) {
      setSelected((prev) => {
        const next = new Set(prev);
        ids.forEach((id) => next.delete(id));
        return next;
      });
      return;
    }
    if (more) {
      setBusy(true);
      try {
        ids.push(...(await loadRestOfGroup(group)));
      } catch (err) {
        setNotice(`Could not load all of ${group.label}: ${errorMessage(err)}`);
      } finally {
        setBusy(false);
      }
    }
    setSelected((prev) => new Set([...prev, ...ids]));
  }

  // Follow a queued auto develop job, then show what it did and refresh the tiles.
  useEffect(() => {
    if (!autoJob) return;
    let alive = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const poll = async () => {
      try {
        const job = await client.getJob(autoJob.id);
        if (!alive) return;
        if (job.status === "queued" || job.status === "running") {
          const progress = job.progress_total
            ? ` (${job.progress_done}/${job.progress_total})`
            : job.status === "queued"
              ? " (waiting for the PC worker)"
              : "";
          setNotice(`Auto-developing ${autoJob.count} photo(s) on the PC${progress}…`);
          timer = setTimeout(() => void poll(), AUTO_POLL_MS);
          return;
        }
        setAutoJob(null);
        setNotice(autoDevelopSummary(job));
        setReload((n) => n + 1);
      } catch (err) {
        if (!alive) return;
        setAutoJob(null);
        setNotice(`Could not follow auto develop: ${errorMessage(err)}`);
      }
    };
    timer = setTimeout(() => void poll(), AUTO_POLL_MS);
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [client, autoJob]);

  async function bulk(action: () => Promise<string>) {
    setBusy(true);
    setNotice(null);
    try {
      setNotice(await action());
      setReload((n) => n + 1);
      onCatalogChanged?.();
    } catch (err) {
      setNotice(`Failed: ${errorMessage(err)}`);
    } finally {
      setBusy(false);
    }
  }

  const ids = [...selected];

  function rateSelection(rating: number) {
    void bulk(async () => {
      const { updated } = await client.bulkUpdateAssets({ asset_ids: ids, rating });
      return rating ? `Rated ${updated} item(s) ${rating}★` : `Cleared ${updated} rating(s)`;
    });
  }

  function tagSelection(mode: "add" | "remove") {
    const tag = bulkTag.trim();
    if (!tag) return;
    void bulk(async () => {
      const body =
        mode === "add"
          ? { asset_ids: ids, add_tags: [tag] }
          : { asset_ids: ids, remove_tags: [tag] };
      const { updated } = await client.bulkUpdateAssets(body);
      setBulkTag("");
      return `${mode === "add" ? "Tagged" : "Untagged"} ${updated} item(s) “${tag}”`;
    });
  }

  function addSelectionToAlbum() {
    const name = bulkAlbum.trim();
    if (!name) return;
    void bulk(async () => {
      const existing = albums.find((a) => a.name.toLowerCase() === name.toLowerCase());
      const album = existing
        ? await client.addToAlbum(existing.id, ids)
        : await client.createAlbum({ name, asset_ids: ids });
      setBulkAlbum("");
      return `${existing ? "Added to" : "Created"} album “${album.name}” (${album.asset_count} items)`;
    });
  }

  function removeSelectionFromAlbum() {
    if (!albumId) return;
    void bulk(async () => {
      const album = await client.removeFromAlbum(albumId, ids);
      setSelected(new Set());
      return `Removed from “${album.name}”`;
    });
  }

  function autoDevelopSelection() {
    void bulk(async () => {
      const { job, queued, skipped } = await client.autoDevelop(ids);
      const note = skipped ? ` (${skipped} skipped: already edited or not photos)` : "";
      if (job) setAutoJob({ id: job.id, count: queued });
      return queued
        ? `Auto-developing ${queued} photo(s) on the PC${note}`
        : `Nothing to auto-develop${note}`;
    });
  }

  /** Edit info of the whole selection; errors are shown by the editor. */
  async function editSelection(metadata: MetadataEdit) {
    let updated = 0;
    for (let i = 0; i < ids.length; i += BULK_CHUNK) {
      const chunk = ids.slice(i, i + BULK_CHUNK);
      updated += (await client.bulkUpdateAssets({ asset_ids: chunk, metadata })).updated;
    }
    setNotice(`Updated the info of ${updated} item(s)`);
    setReload((n) => n + 1);
    onCatalogChanged?.();
  }

  function assetChanged(updated: AssetSummary) {
    setState((s) => ({
      ...s,
      items: s.items.map((a) =>
        a.id === updated.id
          ? {
              ...a,
              rating: updated.rating,
              tags: updated.tags,
              title: updated.title,
              location: updated.location,
              captured_at: updated.captured_at,
              sort_at: updated.sort_at,
            }
          : a,
      ),
    }));
    onCatalogChanged?.();
  }

  const smartActive = smartSearch && query.trim() !== "";
  const groups = useMemo(
    () =>
      smartActive
        ? items.length
          ? [
              {
                key: "smart-results",
                label: "Best matches",
                depth: 0,
                items: items.map((asset, index) => ({ asset, index })),
                children: [],
              },
            ]
          : []
        : groupItems(items, groupBy),
    [items, groupBy, smartActive],
  );
  const activeFilters = (filters.tag ? 1 : 0) + (filters.camera ? 1 : 0) + (filters.year ? 1 : 0);
  const filtered = query.trim() !== "" || filters.minRating > 0 || activeFilters > 0;
  const tagNames = facets?.tags.map((t) => t.value) ?? [];
  const showFilterRow = filtersOpen || activeFilters > 0;

  return (
    <section
      aria-label={albumId ? "Album" : "Library"}
      className="fm-library"
      style={{ "--fm-tile-min": `${tileSize}px` } as CSSProperties}
    >
      <div className="fm-workarea">
        <div className="fm-libbar">
          <div className="fm-libbar-title">
            {heading ?? <h2>Library</h2>}
            <span className="fm-muted fm-num">
              {state.loading ? "Loading…" : `${state.total} items`}
            </span>
          </div>
          <div className="fm-libbar-tools">
            <select
              aria-label="Sort"
              value={filters.sort}
              onChange={(e) => applyFilters({ sort: e.target.value as Filters["sort"] })}
            >
              <option value="newest">Date taken (newest)</option>
              <option value="oldest">Date taken (oldest)</option>
            </select>
            <select
              aria-label="Group by"
              title="Group the grid by month, calendar week or day"
              value={groupBy}
              onChange={(e) => changeGroupBy(e.target.value as GroupBy)}
            >
              {(Object.keys(GROUP_BY_LABELS) as GroupBy[]).map((by) => (
                <option key={by} value={by}>
                  By {GROUP_BY_LABELS[by].toLowerCase()}
                </option>
              ))}
            </select>
            <button
              type="button"
              className={showFilterRow ? "fm-btn fm-btn-active" : "fm-btn"}
              aria-expanded={showFilterRow}
              aria-controls="fm-filter-row"
              onClick={() => setFiltersOpen((o) => !o)}
            >
              <Filter aria-hidden="true" />
              Filter
              {activeFilters > 0 && (
                <span className="fm-pill fm-pill-accent fm-num">{activeFilters}</span>
              )}
            </button>
            <span className="fm-rating-filter">
              <StarRating
                size="sm"
                label="Minimum rating"
                itemLabel={(n) => `At least ${n} star${n > 1 ? "s" : ""}`}
                value={filters.minRating}
                onChange={(n) => applyFilters({ minRating: n })}
              />
            </span>
            {query.trim() !== "" && (
              <button
                type="button"
                className={smartSearch ? "fm-btn fm-btn-active" : "fm-btn"}
                aria-pressed={smartSearch}
                title="Search by visual meaning (Italian/English) and optional AI query understanding"
                onClick={() => setSmartSearch((s) => !s)}
              >
                <Sparkles aria-hidden="true" />
                Smart search
              </button>
            )}
            {filtered && (
              <button type="button" className="fm-btn fm-btn-ghost" onClick={clearFilters}>
                <X aria-hidden="true" />
                Clear filters
              </button>
            )}
            <label className="fm-density" title="Thumbnail size">
              <Grid3x3 aria-hidden="true" />
              <input
                type="range"
                aria-label="Thumbnail size"
                min={TILE_SIZES.min}
                max={TILE_SIZES.max}
                step={10}
                value={tileSize}
                onChange={(e) => changeTileSize(Number(e.target.value))}
              />
              <Grid2x2 aria-hidden="true" />
            </label>
          </div>
        </div>

        {smartSearch && query.trim() !== "" && searchMeta && (
          <div className="fm-smart-banner" role="status">
            <Sparkles aria-hidden="true" />
            <span>
              {searchMeta.semanticUsed
                ? "Smart search · visual + keywords (best matches first)"
                : "Smart search · keywords only (index photos in Sources for visual matching)"}
            </span>
            {searchMeta.parsed.provider === "openai_compat" && (
              <>
                {searchMeta.parsed.min_rating && (
                  <span className="fm-pill">{searchMeta.parsed.min_rating}+ ★</span>
                )}
                {(searchMeta.parsed.date_from || searchMeta.parsed.date_to) && (
                  <span className="fm-pill">
                    {searchMeta.parsed.date_from ?? "…"} – {searchMeta.parsed.date_to ?? "…"}
                  </span>
                )}
                {searchMeta.parsed.place && (
                  <span className="fm-pill">{searchMeta.parsed.place}</span>
                )}
                {searchMeta.parsed.asset_type && (
                  <span className="fm-pill">{searchMeta.parsed.asset_type}</span>
                )}
              </>
            )}
          </div>
        )}

        {showFilterRow && (
          <div className="fm-filter-row" id="fm-filter-row" role="group" aria-label="Filters">
            <select
              aria-label="Tag"
              value={filters.tag}
              onChange={(e) => applyFilters({ tag: e.target.value })}
            >
              <option value="">Any tag</option>
              {facets?.tags.map((t) => (
                <option key={t.value} value={t.value}>
                  {t.value} ({t.count})
                </option>
              ))}
            </select>
            <select
              aria-label="Camera"
              value={filters.camera}
              onChange={(e) => applyFilters({ camera: e.target.value })}
            >
              <option value="">Any camera</option>
              {facets?.cameras.map((c) => (
                <option key={c.value} value={c.value}>
                  {c.value} ({c.count})
                </option>
              ))}
            </select>
            <select
              aria-label="Year"
              value={filters.year}
              onChange={(e) => applyFilters({ year: e.target.value })}
            >
              <option value="">Any year</option>
              {facets?.years.map((y) => (
                <option key={y.value} value={y.value}>
                  {y.value} ({y.count})
                </option>
              ))}
            </select>
          </div>
        )}

        {selecting && (
          <div className="fm-bulkbar" role="toolbar" aria-label="Selection">
            <strong className="fm-num">{selected.size} selected</strong>
            <select
              aria-label="Rate selection"
              value=""
              disabled={busy}
              onChange={(e) => e.target.value !== "" && rateSelection(Number(e.target.value))}
            >
              <option value="">Rate…</option>
              {[1, 2, 3, 4, 5].map((n) => (
                <option key={n} value={n}>
                  {"★".repeat(n)}
                </option>
              ))}
              <option value={0}>Clear rating</option>
            </select>
            <span className="fm-inline-form">
              <input
                aria-label="Tag for selection"
                placeholder="Tag"
                list="fm-bulk-tags"
                maxLength={100}
                value={bulkTag}
                onChange={(e) => setBulkTag(e.target.value)}
              />
              <datalist id="fm-bulk-tags">
                {tagNames.map((t) => (
                  <option key={t} value={t} />
                ))}
              </datalist>
              <button
                type="button"
                className="fm-btn"
                disabled={busy || !bulkTag.trim()}
                onClick={() => tagSelection("add")}
              >
                Add tag
              </button>
              <button
                type="button"
                className="fm-btn"
                disabled={busy || !bulkTag.trim()}
                onClick={() => tagSelection("remove")}
              >
                Remove tag
              </button>
            </span>
            <span className="fm-inline-form">
              <input
                aria-label="Album for selection"
                placeholder="Album (new or existing)"
                list="fm-bulk-albums"
                maxLength={200}
                value={bulkAlbum}
                onChange={(e) => setBulkAlbum(e.target.value)}
              />
              <datalist id="fm-bulk-albums">
                {albums.map((a) => (
                  <option key={a.id} value={a.name} />
                ))}
              </datalist>
              <button
                type="button"
                className="fm-btn fm-btn-primary"
                disabled={busy || !bulkAlbum.trim()}
                onClick={addSelectionToAlbum}
              >
                Add to album
              </button>
            </span>
            {albumId && (
              <button
                type="button"
                className="fm-btn"
                disabled={busy}
                onClick={removeSelectionFromAlbum}
              >
                Remove from album
              </button>
            )}
            <button
              type="button"
              className="fm-btn"
              disabled={busy}
              onClick={() => setEditingSelection(true)}
              title="Title, description, date, location, camera for all selected items"
            >
              <Pencil aria-hidden="true" />
              Edit info…
            </button>
            <button
              type="button"
              className="fm-btn"
              disabled={busy}
              onClick={autoDevelopSelection}
              title="Give each unedited photo an automatic starting edit (an Auto version)"
            >
              <Wand2 aria-hidden="true" />
              Auto develop
            </button>
            <span className="fm-bulkbar-end">
              <button
                type="button"
                className="fm-btn fm-btn-ghost"
                onClick={() => setSelected(new Set(items.map((a) => a.id)))}
              >
                Select all loaded
              </button>
              <button
                type="button"
                className="fm-btn fm-btn-ghost"
                onClick={() => setSelected(new Set())}
              >
                Clear selection
              </button>
            </span>
          </div>
        )}
        {notice && (
          <p className="fm-notice" role="status">
            {notice}
          </p>
        )}

        {state.error && (
          <p role="alert" className="fm-error">
            Could not load the library: {state.error}
          </p>
        )}

        {!state.loading && !state.error && items.length === 0 && (
          <div className="fm-empty">
            {filtered ? (
              "Nothing matches these filters."
            ) : albumId ? (
              "This album is empty. Select photos in the Library and use “Add to album”."
            ) : (
              <>
                Nothing catalogued yet. Add a folder on your PC with{" "}
                <code>fotomind-worker roots add &lt;folder&gt;</code>, then press <em>Scan now</em>{" "}
                in Sources.
              </>
            )}
          </div>
        )}

        {groups.map(function renderGroup(group: Group): ReactNode {
          const isCollapsed = collapsed.has(group.key);
          // The section holding the last loaded item may continue on the next page.
          const more =
            state.cursor != null && group.items[group.items.length - 1]?.index === items.length - 1;
          const selectedHere = group.items.filter(({ asset }) => selected.has(asset.id)).length;
          const allSelected = selectedHere === group.items.length && !more;
          const count = `${group.items.length}${more ? "+" : ""}`;
          const Heading = group.depth === 0 ? "h3" : group.depth === 1 ? "h4" : "h5";
          return (
            <div key={group.key} className={`fm-group fm-group-depth-${group.depth}`}>
              <Heading
                className={
                  selectedHere > 0 ? "fm-group-head fm-group-head-selected" : "fm-group-head"
                }
              >
                <input
                  type="checkbox"
                  className="fm-group-select"
                  aria-label={`Select all in ${group.label}`}
                  title={
                    allSelected
                      ? `Deselect ${group.label}`
                      : `Select all ${count} items in ${group.label}`
                  }
                  checked={allSelected}
                  ref={(el) => {
                    if (el) el.indeterminate = selectedHere > 0 && !allSelected;
                  }}
                  disabled={busy}
                  onChange={() => void toggleGroupSelection(group, more && !allSelected)}
                />
                <button
                  type="button"
                  aria-expanded={!isCollapsed}
                  onClick={() => toggleGroup(group.key)}
                >
                  {isCollapsed ? (
                    <ChevronRight aria-hidden="true" />
                  ) : (
                    <ChevronDown aria-hidden="true" />
                  )}
                  {group.label}
                </button>
                <span className="fm-muted fm-num" aria-hidden="true">
                  {selectedHere > 0 ? `${selectedHere} of ${count}` : count}
                </span>
              </Heading>
              {!isCollapsed && group.children.length > 0 && group.children.map(renderGroup)}
              {!isCollapsed && group.children.length === 0 && (
                <ul className={selecting ? "fm-grid fm-selecting" : "fm-grid"}>
                  {group.items.map(({ asset }) => {
                    const isSelected = selected.has(asset.id);
                    const format = fileFormat(asset.display_name);
                    const classes = ["fm-tile-wrap"];
                    if (isSelected) classes.push("fm-selected");
                    if (asset.id === currentId) classes.push("fm-current");
                    return (
                      <li key={asset.id} className={classes.join(" ")}>
                        <button
                          type="button"
                          className="fm-tile"
                          onClick={() => clickTile(asset.id)}
                          onDoubleClick={() => !selecting && setOpenId(asset.id)}
                          title={asset.display_name}
                        >
                          {(asset.edit_thumbnail_url ?? asset.thumbnail_url) ? (
                            <img
                              src={client.url((asset.edit_thumbnail_url ?? asset.thumbnail_url)!)}
                              alt={asset.display_name}
                              loading="lazy"
                            />
                          ) : (
                            <span className="fm-tile-placeholder">{asset.display_name}</span>
                          )}
                          {asset.edit_session_id && (
                            <span className="fm-tile-edited" title="Developed version shown">
                              <SlidersHorizontal aria-hidden="true" />
                              Edited
                            </span>
                          )}
                          <span className="fm-tile-corner" aria-hidden="true">
                            {asset.asset_type === "video" ? <Film /> : <ImageIcon />}
                            {asset.is_paired ? (
                              <span>RAW+JPG</span>
                            ) : (
                              (asset.has_raw || isRawFormat(format)) && <span>RAW</span>
                            )}
                          </span>
                          {asset.asset_type === "video" && (
                            <span className="fm-tile-duration fm-num">
                              <Play aria-hidden="true" />
                              {formatDuration(asset.duration_s)}
                            </span>
                          )}
                          {asset.availability !== "online" && (
                            <span className="fm-tile-warn">
                              <CloudOff aria-hidden="true" />
                              {asset.availability}
                            </span>
                          )}
                        </button>
                        <input
                          type="checkbox"
                          className="fm-select"
                          aria-label={`Select ${asset.display_name}`}
                          checked={isSelected}
                          onChange={() => toggle(asset.id)}
                        />
                        <div className="fm-tile-meta">
                          {asset.rating > 0 && <StarDisplay value={asset.rating} />}
                          {asset.location && (
                            <span
                              className="fm-tile-located"
                              title={asset.location.label ?? "Has a location"}
                            >
                              <MapPin aria-label="Has a location" />
                            </span>
                          )}
                        </div>
                      </li>
                    );
                  })}
                </ul>
              )}
            </div>
          );
        })}

        {state.cursor && (
          <div className="fm-more">
            <button type="button" className="fm-btn" onClick={loadMore} disabled={state.loading}>
              {state.loading ? "Loading…" : "Load more"}
            </button>
          </div>
        )}
      </div>

      <aside className="fm-inspector" aria-label="Details">
        {current && openId === null ? (
          <AssetInspector
            client={client}
            asset={current}
            albums={albums}
            tagSuggestions={tagNames}
            onChanged={assetChanged}
            onShowOnMap={onShowOnMap}
            hotkeys
            preview
            actions={
              <>
                <button
                  type="button"
                  className="fm-icon-btn"
                  aria-label="Open viewer"
                  title="Open viewer (or click the photo again)"
                  onClick={() => setOpenId(current.id)}
                >
                  <Maximize2 aria-hidden="true" />
                </button>
                {onDevelop && current.asset_type === "photo" && (
                  <button
                    type="button"
                    className="fm-icon-btn"
                    aria-label="Develop"
                    title="Develop this photo"
                    onClick={() => onDevelop(current.id)}
                  >
                    <SlidersHorizontal aria-hidden="true" />
                  </button>
                )}
                <button
                  type="button"
                  className="fm-icon-btn"
                  aria-label="Close details"
                  title="Close details"
                  onClick={() => setCurrentId(null)}
                >
                  <X aria-hidden="true" />
                </button>
              </>
            }
          />
        ) : (
          <div className="fm-inspector-empty">
            <MousePointerClick aria-hidden="true" />
            <p>Select a photo or video to see its details, rating and tags.</p>
            <p className="fm-small">
              Click again or double-click to open it large. Keys <kbd>←</kbd> <kbd>→</kbd> move,{" "}
              <kbd>0</kbd>–<kbd>5</kbd> rate.
            </p>
          </div>
        )}
      </aside>

      {openAsset && (
        <AssetViewer
          client={client}
          asset={openAsset}
          hasPrev={prevAsset !== undefined}
          hasNext={nextAsset !== undefined}
          onPrev={() => prevAsset && setOpenId(prevAsset.id)}
          onNext={() => nextAsset && setOpenId(nextAsset.id)}
          onClose={() => {
            setCurrentId(openId);
            setOpenId(null);
          }}
          albums={albums}
          tagSuggestions={tagNames}
          onChanged={assetChanged}
          onShowOnMap={onShowOnMap}
          onDevelop={onDevelop}
        />
      )}

      {editingSelection && (
        <MetadataEditor
          client={client}
          count={selected.size}
          onSubmit={editSelection}
          onClose={() => setEditingSelection(false)}
        />
      )}
    </section>
  );
}
