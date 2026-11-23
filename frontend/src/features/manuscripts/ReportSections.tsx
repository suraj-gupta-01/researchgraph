import DataTable, { type Column } from "../../components/DataTable";
import EntityLink from "../../components/EntityLink";
import MetricBar from "../../components/MetricBar";
import TrendBadge, { type TrendLabel } from "../../components/TrendBadge";
import { formatCount, formatScore } from "../../lib/format";
import type { ManuscriptKeyword, ManuscriptNovelty, SimilarPaper, TopicPlacement } from "../../api/manuscripts";

const COVERAGE: Record<ManuscriptKeyword["coverage"], { label: string; className: string }> = {
  covered: { label: "Covered", className: "text-muted" },
  rare: { label: "Rare in corpus", className: "text-trend-emerging" },
  absent: { label: "Not in corpus", className: "font-medium text-trend-emerging" },
};

const TREND_LABELS: readonly string[] = ["Emerging", "Declining", "Converging", "Stable"];

export function KeywordTable({ keywords }: { keywords: ManuscriptKeyword[] }) {
  const columns: Column<ManuscriptKeyword>[] = [
    {
      key: "term",
      label: "Phrase",
      render: (k) =>
        k.topic_id !== null ? (
          <EntityLink kind="topic" id={k.topic_id}>
            {k.term}
          </EntityLink>
        ) : (
          k.term
        ),
    },
    { key: "score", label: "Weight", align: "right", render: (k) => formatScore(k.score) },
    { key: "count", label: "In manuscript", align: "right", render: (k) => formatCount(k.count) },
    { key: "papers", label: "Corpus papers", align: "right", render: (k) => formatCount(k.corpus_papers) },
    {
      key: "coverage",
      label: "Coverage",
      render: (k) => <span className={`text-sm ${COVERAGE[k.coverage].className}`}>{COVERAGE[k.coverage].label}</span>,
    },
  ];
  if (keywords.length === 0) return <p className="mt-2 text-sm text-muted">No key phrases could be extracted.</p>;
  return <DataTable columns={columns} rows={keywords} rowKey={(k) => k.term} />;
}

export function SimilarPapers({ papers }: { papers: SimilarPaper[] }) {
  if (papers.length === 0) return <p className="mt-2 text-sm text-muted">No corpus paper shares terms with this manuscript.</p>;
  const max = papers[0].similarity;
  return (
    <ol className="mt-3 divide-y divide-rule border-y border-rule">
      {papers.map((p) => (
        <li key={p.paper_id} className="grid gap-x-6 gap-y-2 py-3 md:grid-cols-[minmax(0,1fr)_14rem]">
          <div className="min-w-0">
            <EntityLink kind="paper" id={p.paper_id}>
              {p.title}
            </EntityLink>
            <p className="mt-0.5 text-sm text-muted">
              {p.publication_year}
              {p.venue_name && <> &middot; {p.venue_name}</>} &middot; cited {formatCount(p.citation_count)}
            </p>
            {p.shared_terms.length > 0 && <p className="mt-0.5 text-sm">Shared: {p.shared_terms.join(", ")}</p>}
          </div>
          <MetricBar label="Similarity" value={p.similarity} max={max} formatValue={(v) => v.toFixed(2)} />
        </li>
      ))}
    </ol>
  );
}

const VIA: Record<TopicPlacement["matched_via"], string> = {
  keyword: "Named in the manuscript",
  neighbours: "Topic of similar papers",
  both: "Named, and a topic of similar papers",
};

export function TopicPlacementTable({ topics }: { topics: TopicPlacement[] }) {
  if (topics.length === 0) return <p className="mt-2 text-sm text-muted">The manuscript matches no existing topic.</p>;
  const columns: Column<TopicPlacement>[] = [
    {
      key: "name",
      label: "Topic",
      render: (t) => (
        <EntityLink kind="topic" id={t.topic_id}>
          {t.name}
        </EntityLink>
      ),
    },
    { key: "strength", label: "Match", align: "right", render: (t) => formatScore(t.strength) },
    { key: "via", label: "Why", render: (t) => <span className="text-sm text-muted">{VIA[t.matched_via]}</span> },
    { key: "papers", label: "Papers", align: "right", render: (t) => formatCount(t.paper_count) },
    {
      key: "trend",
      label: "Latest trend",
      render: (t) =>
        t.trend_label && TREND_LABELS.includes(t.trend_label) ? (
          <span>
            <TrendBadge label={t.trend_label as TrendLabel} />
            {t.trend_year && <span className="ml-1 text-sm text-muted">({t.trend_year})</span>}
          </span>
        ) : (
          <span className="text-sm text-muted">Not classified</span>
        ),
    },
  ];
  return <DataTable columns={columns} rows={topics} rowKey={(t) => t.topic_id} />;
}

const BAND_TEXT: Record<NonNullable<ManuscriptNovelty["band"]>, string> = {
  sparse: "Sparse: few corpus papers are this close to each other, so this area is thinly covered.",
  moderate: "Moderate: the area has some closely related work.",
  crowded: "Crowded: the corpus already has a lot of closely related work.",
};

export function NoveltyPanel({ novelty }: { novelty: ManuscriptNovelty }) {
  return (
    <div className="mt-3 grid gap-6 md:grid-cols-2">
      <div>
        {novelty.percentile !== null && novelty.band !== null ? (
          <MetricBar
            label="How crowded the area is"
            value={novelty.percentile}
            max={100}
            formatValue={(v) => `${Math.round(v)}th percentile`}
            explanation={`${BAND_TEXT[novelty.band]} Compared with how close each corpus paper is to its own nearest neighbours.`}
          />
        ) : (
          <p className="text-sm text-muted">Not measured: the corpus has no papers to compare with.</p>
        )}
      </div>
      <div>
        <p className="text-sm font-medium">Phrases the corpus barely covers</p>
        {novelty.gaps.length > 0 ? (
          <ul className="mt-1 flex flex-wrap gap-1.5">
            {novelty.gaps.map((g) => (
              <li key={g} className="bg-accent-soft px-2 py-0.5 text-sm">
                {g}
              </li>
            ))}
          </ul>
        ) : (
          <p className="mt-1 text-sm text-muted">None: every key phrase is well covered.</p>
        )}
        <p className="mt-1 text-xs text-muted">Possible novel contributions, or terms worth checking against the wider literature.</p>
      </div>
    </div>
  );
}
