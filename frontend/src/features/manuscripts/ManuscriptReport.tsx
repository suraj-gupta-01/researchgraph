import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import Method from "../../components/Method";
import NoticeBar from "../../components/NoticeBar";
import { ApiError } from "../../api/client";
import {
  deleteManuscript,
  errorMessage,
  manuscriptReport,
  reanalyseManuscript,
  type ManuscriptReport as Report,
} from "../../api/manuscripts";
import { formatCount, formatDate } from "../../lib/format";
import {
  CommunityFitTable,
  KeywordTable,
  NoveltyPanel,
  ResearcherTable,
  SimilarPapers,
  TopicPlacementTable,
  VenueList,
} from "./ReportSections";

function sourceLine(r: Report): string {
  const s = r.source;
  const kind = s.kind === "pdf" ? "PDF" : s.kind === "docx" ? "Word document" : "Pasted text";
  const parts = [s.filename ? `${kind} “${s.filename}”` : kind];
  if (s.pages) parts.push(`${s.pages} ${s.pages === 1 ? "page" : "pages"}`);
  if (s.ocr_pages) parts.push(`${s.ocr_pages} read with OCR`);
  parts.push(`${formatCount(s.chars)} characters analysed`);
  return parts.join(" · ");
}

function explainMethod(r: Report): string {
  const model = r.method.parameters.semantic_model;
  const ranking =
    typeof model === "string" && model !== "none"
      ? `equal parts shared wording (TF-IDF cosine) and meaning (cosine of ${model} sentence embeddings, computed on this server)`
      : "shared wording (TF-IDF cosine)";
  return (
    "TF-IDF over corpus titles and abstracts (1-3 word phrases). Keywords are weighted by use in the manuscript times rarity in the corpus. " +
    `Similar papers are ranked by ${ranking}. Topics come from phrases that name a topic and from the topics of the nearest papers, ` +
    "with each topic's latest trend label. Communities, researchers and venues are weighted by how close their papers are."
  );
}

function Section({ id, title, children }: { id: string; title: string; children: React.ReactNode }) {
  return (
    <section className="mt-8" aria-labelledby={id}>
      <h2 id={id} className="font-serif text-xl font-semibold">
        {title}
      </h2>
      {children}
    </section>
  );
}

export default function ManuscriptReport() {
  const { id = "" } = useParams();
  const navigate = useNavigate();
  const [report, setReport] = useState<Report | null>(null);
  const [error, setError] = useState<{ status?: number; message: string } | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const ctl = new AbortController();
    setReport(null);
    setError(null);
    manuscriptReport(id, ctl.signal)
      .then(setReport)
      .catch((e) => {
        if ((e as Error).name !== "AbortError") setError({ status: e instanceof ApiError ? e.status : undefined, message: errorMessage(e) });
      });
    return () => ctl.abort();
  }, [id]);

  const reanalyse = async () => {
    setBusy(true);
    try {
      setReport(await reanalyseManuscript(id));
    } catch (e) {
      setError({ message: errorMessage(e) });
    } finally {
      setBusy(false);
    }
  };

  const remove = async () => {
    if (!window.confirm("Delete this analysis and its stored text?")) return;
    try {
      await deleteManuscript(id);
      navigate("/manuscripts");
    } catch (e) {
      setError({ message: errorMessage(e) });
    }
  };

  if (error?.status === 404) {
    return (
      <div>
        <h1 className="font-serif text-2xl font-semibold">Manuscript not found</h1>
        <p className="mt-2 text-sm">
          It may have been deleted. <Link to="/manuscripts" className="text-accent underline">Back to your analyses</Link>
        </p>
      </div>
    );
  }
  if (!report) {
    return error ? (
      <p role="alert" className="text-sm text-warn">
        Could not load the report ({error.message}).
      </p>
    ) : (
      <p className="py-10 text-sm text-muted">Loading&hellip;</p>
    );
  }

  return (
    <div>
      <p className="text-sm">
        <Link to="/manuscripts" className="text-accent underline decoration-1 underline-offset-2">
          Compare a manuscript
        </Link>
      </p>
      <h1 className="mt-2 font-serif text-2xl font-semibold">{report.title ?? "Untitled manuscript"}</h1>
      <p className="mt-1 text-sm text-muted">
        {sourceLine(report)} &middot; compared with {formatCount(report.corpus.papers)} corpus papers on {formatDate(report.analysed_at)}
      </p>
      <div className="mt-3 flex gap-3">
        <button type="button" onClick={reanalyse} disabled={busy} className="rounded-sm border border-rule-strong px-3 py-1 text-sm hover:bg-accent-soft disabled:opacity-60">
          {busy ? "Re-running…" : "Re-run against the current corpus"}
        </button>
        <button type="button" onClick={remove} className="rounded-sm border border-rule-strong px-3 py-1 text-sm hover:text-warn">
          Delete
        </button>
      </div>
      {error && (
        <p role="alert" className="mt-3 text-sm text-warn">
          {error.message}
        </p>
      )}

      <div className="mt-5">
        {report.stale && <NoticeBar kind="stale">The corpus has changed since this analysis. Re-run it to compare with the current papers.</NoticeBar>}
        {report.notices.map((n) => (
          <NoticeBar key={n} kind="info">
            {n}
          </NoticeBar>
        ))}
      </div>

      {report.abstract && (
        <Section id="ms-abstract" title="Abstract">
          <p className="mt-2 max-w-3xl font-serif text-[15px] leading-relaxed">{report.abstract}</p>
        </Section>
      )}

      <Section id="ms-keywords" title="Key phrases">
        <p className="mt-1 text-sm text-muted">Weighted by how often the manuscript uses a phrase and how rare it is across the corpus.</p>
        <div className="mt-3">
          <KeywordTable keywords={report.keywords} />
        </div>
      </Section>

      <Section id="ms-similar" title="Most similar papers">
        <SimilarPapers papers={report.similar} />
      </Section>

      <Section id="ms-topics" title="Topics and trends">
        <div className="mt-3">
          <TopicPlacementTable topics={report.topics} />
        </div>
      </Section>

      <Section id="ms-novelty" title="Novelty and gaps">
        <NoveltyPanel novelty={report.novelty} />
      </Section>

      <Section id="ms-communities" title="Research communities it fits">
        <p className="mt-1 text-sm text-muted">The communities whose members wrote the closest papers.</p>
        <div className="mt-3">
          <CommunityFitTable communities={report.communities ?? []} />
        </div>
      </Section>

      <Section id="ms-researchers" title="Researchers working on this">
        <p className="mt-1 text-sm text-muted">
          Authors of the closest papers: possible reviewers, collaborators or related work to cite. Check for conflicts of interest before
          suggesting a reviewer.
        </p>
        <div className="mt-3">
          <ResearcherTable authors={report.authors ?? []} />
        </div>
      </Section>

      <Section id="ms-venues" title="Where similar work appears">
        <VenueList venues={report.venues ?? []} />
      </Section>

      <Method
        algorithm={report.method.algorithm}
        detectionDate={report.analysed_at}
        linkToMethods={false}
        explanation={explainMethod(report)}
      />
    </div>
  );
}
