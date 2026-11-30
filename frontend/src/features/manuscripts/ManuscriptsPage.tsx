import { useEffect, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import Pagination from "../../components/Pagination";
import { deleteManuscript, errorMessage, listManuscripts, type ManuscriptSummary } from "../../api/manuscripts";
import { getNum, setNum } from "../../lib/urlState";
import { formatDate } from "../../lib/format";
import UploadForm from "./UploadForm";

const PAGE_SIZE = 10;
const KIND: Record<ManuscriptSummary["source_kind"], string> = { pdf: "PDF", docx: "Word", text: "Pasted text" };

export default function ManuscriptsPage() {
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const offset = getNum(params, "offset") ?? 0;
  const [data, setData] = useState<{ items: ManuscriptSummary[]; total: number } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [reload, setReload] = useState(0);

  useEffect(() => {
    const ctl = new AbortController();
    listManuscripts(offset, PAGE_SIZE, ctl.signal)
      .then((r) => {
        setData({ items: r.items, total: r.total });
        setError(null);
      })
      .catch((e) => {
        if ((e as Error).name !== "AbortError") setError(errorMessage(e));
      });
    return () => ctl.abort();
  }, [offset, reload]);

  const remove = async (m: ManuscriptSummary) => {
    if (!window.confirm(`Delete “${m.title ?? "Untitled manuscript"}” and its stored text?`)) return;
    try {
      await deleteManuscript(m.id);
      setReload((n) => n + 1);
    } catch (e) {
      setError(errorMessage(e));
    }
  };

  return (
    <div>
      <h1 className="font-serif text-2xl font-semibold">Compare a manuscript</h1>
      <p className="mt-1 max-w-3xl text-sm text-muted">
        Upload a paper or draft to see its key phrases, the most similar papers in the corpus, the topics and trends it belongs to, and the
        phrases the corpus barely covers.
      </p>

      <UploadForm onDone={(r) => navigate(`/manuscripts/${r.id}`)} />

      <section className="mt-10" aria-labelledby="manuscript-history">
        <h2 id="manuscript-history" className="font-serif text-xl font-semibold">
          Your analyses
        </h2>
        {error && (
          <p role="alert" className="mt-3 text-sm text-warn">
            {error}
          </p>
        )}
        {data && data.total === 0 && <p className="mt-3 text-sm text-muted">Nothing analysed yet.</p>}
        {data && data.total > 0 && (
          <>
            <ul className="mt-3 divide-y divide-rule border-y border-rule">
              {data.items.map((m) => (
                <li key={m.id} className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 py-3">
                  <div className="min-w-0">
                    <Link to={`/manuscripts/${m.id}`} className="font-serif text-accent underline decoration-1 underline-offset-2 hover:decoration-2">
                      {m.title ?? "Untitled manuscript"}
                    </Link>
                    <p className="mt-0.5 text-sm text-muted">
                      {KIND[m.source_kind]} &middot; {formatDate(m.created_at)}
                      {m.top_keywords.length > 0 && <> &middot; {m.top_keywords.join(", ")}</>}
                    </p>
                  </div>
                  <button type="button" onClick={() => remove(m)} className="text-sm text-muted underline decoration-1 underline-offset-2 hover:text-warn">
                    Delete
                  </button>
                </li>
              ))}
            </ul>
            <Pagination
              offset={offset}
              limit={PAGE_SIZE}
              total={data.total}
              onPage={(o) =>
                setParams((prev) => {
                  const n = new URLSearchParams(prev);
                  setNum(n, "offset", o || undefined);
                  return n;
                })
              }
            />
          </>
        )}
      </section>
    </div>
  );
}
