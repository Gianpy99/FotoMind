import { useEffect, useRef, useState } from "react";
import { ChevronLeft, ChevronRight, SlidersHorizontal, X } from "lucide-react";
import type { Album, AssetSummary, FotoMindClient } from "@fotomind/api-client";
import { AssetInspector, isTyping, type AssetInspectorProps } from "./AssetInspector";

export interface AssetViewerProps {
  client: FotoMindClient;
  asset: AssetSummary;
  hasPrev: boolean;
  hasNext: boolean;
  onPrev(): void;
  onNext(): void;
  onClose(): void;
  albums?: Album[];
  tagSuggestions?: string[];
  onChanged?(asset: AssetSummary): void;
  onShowOnMap?: AssetInspectorProps["onShowOnMap"];
  /** Open the photo in the Develop workspace (photos only). */
  onDevelop?(assetId: string): void;
}

export function AssetViewer({
  client,
  asset,
  hasPrev,
  hasNext,
  onPrev,
  onNext,
  onClose,
  albums,
  tagSuggestions,
  onChanged,
  onShowOnMap,
  onDevelop,
}: AssetViewerProps) {
  const dialogRef = useRef<HTMLDivElement>(null);
  // The asset whose original is shown; moving to another photo shows its edit again.
  const [originalOf, setOriginalOf] = useState<string | null>(null);
  const showOriginal = originalOf === asset.id;
  const assetId = asset.id;
  const original = asset.preview_url ?? asset.thumbnail_url;
  const edited = asset.edit_preview_url;
  const shown = edited && !showOriginal ? edited : original;

  useEffect(() => {
    dialogRef.current?.focus();
    function onKey(event: KeyboardEvent) {
      if (isTyping(event.target)) return;
      if (event.key === "Escape") onClose();
      else if (event.key === "\\") setOriginalOf((v) => (v === assetId ? null : assetId));
      else if (event.key === "ArrowLeft" && hasPrev) onPrev();
      else if (event.key === "ArrowRight" && hasNext) onNext();
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [hasPrev, hasNext, onPrev, onNext, onClose, assetId]);

  return (
    <div
      className="fm-viewer"
      role="dialog"
      aria-modal="true"
      aria-label={asset.display_name}
      tabIndex={-1}
      ref={dialogRef}
    >
      <div className="fm-viewer-stage">
        <button
          type="button"
          className="fm-viewer-nav"
          onClick={onPrev}
          disabled={!hasPrev}
          aria-label="Previous"
        >
          <ChevronLeft aria-hidden="true" />
        </button>
        {edited && (
          <button
            type="button"
            className="fm-viewer-version"
            aria-pressed={showOriginal}
            title="Toggle the original (\)"
            onClick={() => setOriginalOf(showOriginal ? null : assetId)}
          >
            <SlidersHorizontal aria-hidden="true" />
            {showOriginal ? "Original" : "Edited"}
          </button>
        )}
        {shown ? (
          <img src={client.url(shown)} alt={asset.display_name} />
        ) : (
          <div className="fm-tile-placeholder">No preview yet</div>
        )}
        <button
          type="button"
          className="fm-viewer-nav"
          onClick={onNext}
          disabled={!hasNext}
          aria-label="Next"
        >
          <ChevronRight aria-hidden="true" />
        </button>
      </div>

      <aside className="fm-inspector fm-viewer-inspector" aria-label="Details">
        <AssetInspector
          client={client}
          asset={asset}
          albums={albums}
          tagSuggestions={tagSuggestions}
          onChanged={onChanged}
          onShowOnMap={onShowOnMap}
          hotkeys
          actions={
            <>
              {onDevelop && asset.asset_type === "photo" && (
                <button
                  type="button"
                  className="fm-icon-btn"
                  aria-label="Develop"
                  title="Develop this photo"
                  onClick={() => onDevelop(asset.id)}
                >
                  <SlidersHorizontal aria-hidden="true" />
                </button>
              )}
              <button type="button" className="fm-icon-btn" onClick={onClose} aria-label="Close">
                <X aria-hidden="true" />
              </button>
            </>
          }
        />
      </aside>
    </div>
  );
}
