import DataTable, { type Column } from "../../components/DataTable";
import EntityLink from "../../components/EntityLink";
import MetricBar from "../../components/MetricBar";
import TrendBadge, { type TrendLabel } from "../../components/TrendBadge";
import { formatCount, formatScore, formatSharePercent } from "../../lib/format";
import type {
  CommunityFit,
  ManuscriptKeyword,
  ManuscriptNovelty,
  ResearcherFit,
  SimilarPaper,
  TopicPlacement,
  VenueFit,
} from "../../api/manuscripts";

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
          <div>
            <MetricBar label="Similarity" value={p.similarity} max={max} formatValue={(v) => v.toFixed(2)} />
            {p.semantic !== null && p.semantic !== undefined && (
              <p className="mt-1 text-xs text-muted">
                Wording {formatScore(p.lexical)} &middot; meaning {formatScore(p.semantic)}
              </p>
            )}
          </div>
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

export function CommunityFitTable({ communities }: { communities: CommunityFit[] }) {
  if (communities.length === 0) return <p className="mt-2 text-sm text-muted">No research community is behind the closest papers.</p>;
  const columns: Column<CommunityFit>[] = [
    {
      key: "label",
      label: "Community",
      render: (c) => (
        <EntityLink kind="community" id={c.community_id}>
          {c.label ?? `Community ${c.community_id}`}
        </EntityLink>
      ),
    },
    { key: "share", label: "Share of closest work", align: "right", render: (c) => formatSharePercent(c.share) },
    {
      key: "members",
      label: "Members involved",
      align: "right",
      render: (c) => `${formatCount(c.members_in_neighbourhood)} of ${formatCount(c.member_count)}`,
    },
  ];
  return <DataTable columns={columns} rows={communities} rowKey={(c) => c.community_id} />;
}

export function ResearcherTable({ authors }: { authors: ResearcherFit[] }) {
  if (authors.length === 0) return <p className="mt-2 text-sm text-muted">No researchers found behind the closest papers.</p>;
  const columns: Column<ResearcherFit>[] = [
    {
      key: "name",
      label: "Researcher",
      render: (a) => (
        <span>
          <EntityLink kind="author" id={a.author_id}>
            {a.name}
          </EntityLink>
          {a.is_bridge && (
            <span className="ml-2 bg-accent-soft px-1.5 py-0.5 text-xs font-medium text-accent" title="Among the top 10% of bridge scores: links research communities that otherwise have few ties">
              Bridge
            </span>
          )}
        </span>
      ),
    },
    { key: "share", label: "Share of closest work", align: "right", render: (a) => formatSharePercent(a.share) },
    { key: "similar", label: "Close papers", align: "right", render: (a) => formatCount(a.similar_papers) },
    { key: "papers", label: "All papers", align: "right", render: (a) => formatCount(a.paper_count) },
    {
      key: "communities",
      label: "Communities",
      render: (a) => <span className="text-sm text-muted">{a.communities.length ? a.communities.join(", ") : "\u2014"}</span>,
    },
  ];
  return <DataTable columns={columns} rows={authors} rowKey={(a) => a.author_id} />;
}

export function VenueList({ venues }: { venues: VenueFit[] }) {
  if (venues.length === 0) return <p className="mt-2 text-sm text-muted">The closest papers have no recorded venue.</p>;
  return (
    <ul className="mt-3 divide-y divide-rule border-y border-rule">
      {venues.map((v) => (
        <li key={v.venue_id} className="flex flex-wrap items-baseline justify-between gap-x-4 py-2.5">
          <span>
            <EntityLink kind="venue" id={v.venue_id}>
              {v.name}
            </EntityLink>
            {v.venue_type && <span className="ml-2 text-sm text-muted">{v.venue_type}</span>}
          </span>
          <span className="text-sm tabular-nums text-muted">
            {formatCount(v.similar_papers)} close {v.similar_papers === 1 ? "paper" : "papers"} &middot; {formatSharePercent(v.share)}
          </span>
        </li>
      ))}
    </ul>
  );
}
