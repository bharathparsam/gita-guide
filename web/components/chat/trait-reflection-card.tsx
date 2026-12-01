import type { TraitReflection } from "@/lib/types";
import { typeLabel } from "@/lib/trait-label";
import { BookIcon } from "@/components/icons";

export function TraitReflectionCard({ reflection, citations }: { reflection: TraitReflection; citations?: string[] }) {
  const isLive = reflection.source === "live";
  return (
    <section className={`trait-card${isLive ? " trait-card--live" : ""}`} aria-label={`${isLive ? "Live" : "Offline"} reflection for ${reflection.label}`}>
      {!isLive ? (
        <header className="trait-card-header">
          <div>
            <p className="trait-card-kicker">Offline reflection</p>
            <h2>{reflection.label}</h2>
          </div>
          <span className="trait-type">{typeLabel(reflection.type)}</span>
        </header>
      ) : null}
      <div className="trait-section">
        <h3>What Krishna said</h3>
        <p>{reflection.krishnaSaid}</p>
      </div>
      <div className="trait-section trait-section--practice">
        <h3>How to overcome</h3>
        <p>{reflection.howToOvercome}</p>
      </div>
      <figure className="sloka-card">
        <blockquote lang="sa-Latn">{reflection.sloka}</blockquote>
        <figcaption>Bhagavad Gita {reflection.verse}</figcaption>
      </figure>
      {isLive && citations?.length ? (
        <div className="citations trait-card-citations" aria-label="Sources">
          <span>Sources</span>
          {citations.map((citation) => <span className="citation" key={citation}><BookIcon />{citation}</span>)}
        </div>
      ) : null}
      {!isLive ? (
        <p className="offline-disclosure">
          {reflection.reason === "chosen"
          ? "Curated offline reflection · no provider was contacted"
          : "Curated offline reflection · shown because live guidance was unavailable"}
        </p>
      ) : null}
    </section>
  );
}
