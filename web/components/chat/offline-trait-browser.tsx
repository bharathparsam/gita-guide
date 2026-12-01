"use client";

import type { RefObject } from "react";
import type { TraitExplanation, TraitType } from "@/lib/types";
import { TRAIT_TYPES } from "@/lib/offline-guidance";
import { typeLabel } from "@/lib/trait-label";
import { CloseIcon } from "@/components/icons";

type OfflineTraitBrowserProps = {
  offlineSearchRef: RefObject<HTMLInputElement | null>;
  offlineSearch: string;
  offlineType: TraitType | "all";
  visibleOfflineTraits: readonly TraitExplanation[];
  setOfflineSearch: (value: string) => void;
  setOfflineType: (value: TraitType | "all") => void;
  closeOfflinePicker: () => void;
  chooseOfflineTrait: (trait: TraitExplanation) => void;
};

export function OfflineTraitBrowser({
  offlineSearchRef,
  offlineSearch,
  offlineType,
  visibleOfflineTraits,
  setOfflineSearch,
  setOfflineType,
  closeOfflinePicker,
  chooseOfflineTrait,
}: OfflineTraitBrowserProps) {
  return (
    <section className="offline-picker" id="offline-trait-picker" aria-labelledby="offline-picker-title">
      <header className="offline-picker-header">
        <div>
          <p className="offline-picker-kicker">Curated library</p>
          <h2 id="offline-picker-title">Explore offline guidance</h2>
          <p>Choose a trait or search by what you are experiencing.</p>
        </div>
        <button className="icon-button offline-picker-close" type="button" onClick={closeOfflinePicker} aria-label="Close offline guidance browser">
          <CloseIcon />
        </button>
      </header>

      <div className="offline-search-field">
        <label htmlFor="offline-trait-search">Search emotions, situations, or qualities</label>
        <input
          ref={offlineSearchRef}
          id="offline-trait-search"
          type="search"
          value={offlineSearch}
          onChange={(event) => setOfflineSearch(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Escape") closeOfflinePicker();
          }}
          placeholder="Try anger, focus, loss, patience…"
          autoComplete="off"
        />
      </div>

      <div className="trait-type-filters" aria-label="Filter guidance by type">
        <button type="button" aria-pressed={offlineType === "all"} onClick={() => setOfflineType("all")}>All</button>
        {TRAIT_TYPES.map((type) => (
          <button key={type.id} type="button" aria-pressed={offlineType === type.id} onClick={() => setOfflineType(type.id)}>
            {type.label}
          </button>
        ))}
      </div>

      <div className="offline-results-header" role="status" aria-live="polite">
        <span>{visibleOfflineTraits.length} {visibleOfflineTraits.length === 1 ? "reflection" : "reflections"}</span>
        {offlineType !== "all" || offlineSearch ? <button type="button" onClick={() => { setOfflineType("all"); setOfflineSearch(""); }}>Clear filters</button> : null}
      </div>

      {visibleOfflineTraits.length ? (
        <div className="offline-trait-grid" aria-label="Offline guidance traits">
          {visibleOfflineTraits.map((trait) => (
            <button key={trait.id} type="button" onClick={() => chooseOfflineTrait(trait)}>
              <span>{trait.label}</span>
              <small>{typeLabel(trait.type)}</small>
            </button>
          ))}
        </div>
      ) : (
        <div className="offline-empty">
          <strong>No matching reflection</strong>
          <span>Try a broader word or clear the filters.</span>
        </div>
      )}
    </section>
  );
}
