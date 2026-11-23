import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import UploadForm, { checkFile, checkText } from "./UploadForm";
import ManuscriptReport from "./ManuscriptReport";
import ManuscriptsPage from "./ManuscriptsPage";
import type { ManuscriptReport as Report } from "../../api/manuscripts";

const json = (body: unknown, status = 200) =>
  Promise.resolve(new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } }));

const LONG_TEXT = Array.from({ length: 40 }, (_, i) => `word${i}`).join(" ");

const report = (over: Partial<Report> = {}): Report => ({
  id: "a".repeat(32),
  title: "Federated Learning Across Hospitals",
  created_at: "2026-11-23T10:00:00Z",
  analysed_at: "2026-11-23T10:00:00Z",
  source: { kind: "pdf", filename: "draft.pdf", bytes: 1234, pages: 3, chars: 9000, ocr_pages: 2 },
  abstract: "We apply federated learning to clinical data.",
  notices: ["The references section was left out of the analysis."],
  keywords: [
    { term: "medical imaging", score: 1, count: 4, corpus_papers: 25, coverage: "covered", topic_id: 7 },
    { term: "quantum hedgehog routing", score: 0.97, count: 2, corpus_papers: 0, coverage: "absent", topic_id: null },
  ],
  similar: [
    {
      paper_id: 28,
      title: "Federated Medical Imaging: Lessons from Sparse Updates",
      publication_year: 2021,
      citation_count: 50,
      venue_id: 1,
      venue_name: "Workshop on Example Health Informatics",
      similarity: 0.48,
      lexical: 0.41,
      semantic: 0.55,
      shared_terms: ["medical imaging", "hospitals"],
    },
  ],
  topics: [
    {
      topic_id: 7,
      name: "medical imaging",
      strength: 1,
      matched_via: "both",
      keyword_score: 1,
      neighbour_score: 0.8,
      paper_count: 25,
      trend_label: "Emerging",
      trend_score: 0.4,
      trend_year: 2025,
    },
  ],
  novelty: { crowdedness: 0.44, percentile: 12.5, band: "sparse", gaps: ["quantum hedgehog routing"], absent_keyword_share: 0.04 },
  communities: [{ community_id: 3, label: "Federated Learning + Clinical Data", share: 0.62, members_in_neighbourhood: 9, member_count: 12 }],
  authors: [
    { author_id: 11, name: "Priya Nair", share: 0.12, similar_papers: 4, paper_count: 9, is_bridge: true, bridge_score: 0.3, communities: ["Federated Learning + Clinical Data", "Federated Learning + Edge Computing"] },
    { author_id: 12, name: "Wei Zhang", share: 0.08, similar_papers: 2, paper_count: 5, is_bridge: false, bridge_score: null, communities: [] },
  ],
  venues: [{ venue_id: 4, name: "Workshop on Example Health Informatics", venue_type: "workshop", share: 0.5, similar_papers: 3 }],
  method: { algorithm: "manuscript-hybrid-v2(tfidf+all-MiniLM-L6-v2)", parameters: { top_keywords: 25, semantic_model: "sentence-transformers/all-MiniLM-L6-v2" } },
  corpus: { papers: 140, max_paper_id: 140 },
  stale: false,
  ...over,
});

function renderReport() {
  return render(
    <MemoryRouter initialEntries={[`/manuscripts/${"a".repeat(32)}`]}>
      <Routes>
        <Route path="/manuscripts/:id" element={<ManuscriptReport />} />
      </Routes>
    </MemoryRouter>,
  );
}

describe("upload checks", () => {
  it("accepts PDF and DOCX within the size limit only", () => {
    expect(checkFile(null)).toMatch(/Choose/);
    expect(checkFile(new File(["x"], "draft.pdf"))).toBeNull();
    expect(checkFile(new File(["x"], "draft.DOCX"))).toBeNull();
    expect(checkFile(new File(["x"], "draft.txt"))).toMatch(/Only PDF/);
    const big = new File(["x"], "big.pdf");
    Object.defineProperty(big, "size", { value: 11 * 1024 * 1024 });
    expect(checkFile(big)).toMatch(/larger than 10 MB/);
  });

  it("needs at least 30 words of text", () => {
    expect(checkText("too short")).toMatch(/at least 30 words \(you have 2\)/);
    expect(checkText(LONG_TEXT)).toBeNull();
  });
});

describe("UploadForm", () => {
  beforeEach(() => vi.unstubAllGlobals());
  afterEach(() => vi.unstubAllGlobals());

  it("posts pasted text as multipart with the CSRF header", async () => {
    const fetchMock = vi.fn(() => json(report(), 201));
    vi.stubGlobal("fetch", fetchMock);
    const onDone = vi.fn();
    render(<UploadForm onDone={onDone} />);

    fireEvent.click(screen.getByRole("tab", { name: "Paste text" }));
    fireEvent.change(screen.getByLabelText("Abstract or full text"), { target: { value: LONG_TEXT } });
    fireEvent.change(screen.getByLabelText(/Title/), { target: { value: " My draft " } });
    fireEvent.click(screen.getByRole("button", { name: "Analyse" }));

    await waitFor(() => expect(onDone).toHaveBeenCalledWith(expect.objectContaining({ id: "a".repeat(32) })));
    const [url, init] = fetchMock.mock.calls[0] as unknown as [URL, RequestInit];
    expect(String(url)).toMatch(/\/manuscripts$/);
    expect(init.method).toBe("POST");
    expect((init.headers as Record<string, string>)["X-Requested-With"]).toBe("ResearchGraph");
    const body = init.body as FormData;
    expect(body.get("text")).toBe(LONG_TEXT);
    expect(body.get("title")).toBe("My draft");
  });

  it("refuses short text without calling the API", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    render(<UploadForm onDone={vi.fn()} />);
    fireEvent.click(screen.getByRole("tab", { name: "Paste text" }));
    fireEvent.change(screen.getByLabelText("Abstract or full text"), { target: { value: "too short" } });
    fireEvent.click(screen.getByRole("button", { name: "Analyse" }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/at least 30 words/);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("shows the API's own message on failure", async () => {
    vi.stubGlobal("fetch", vi.fn(() => json({ detail: "The PDF has no text layer (scanned image?). OCR is not supported" }, 422)));
    render(<UploadForm onDone={vi.fn()} />);
    const input = screen.getByLabelText(/PDF or Word/) as HTMLInputElement;
    fireEvent.change(input, { target: { files: [new File(["%PDF-"], "scan.pdf", { type: "application/pdf" })] } });
    fireEvent.click(screen.getByRole("button", { name: "Analyse" }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/OCR is not supported/);
  });
});

describe("ManuscriptReport", () => {
  beforeEach(() => vi.unstubAllGlobals());
  afterEach(() => vi.unstubAllGlobals());

  it("renders every section of the report", async () => {
    vi.stubGlobal("fetch", vi.fn(() => json(report())));
    renderReport();
    expect(await screen.findByRole("heading", { level: 1, name: "Federated Learning Across Hospitals" })).toBeTruthy();
    expect(screen.getByText(/PDF “draft.pdf” · 3 pages · 2 read with OCR/)).toBeTruthy();
    expect(screen.getByText("The references section was left out of the analysis.")).toBeTruthy();

    const keywords = screen.getByRole("region", { name: "Key phrases" });
    expect(within(keywords).getByRole("link", { name: "medical imaging" }).getAttribute("href")).toBe("/topics/7");
    expect(within(keywords).getByText("Not in corpus")).toBeTruthy();

    const similar = screen.getByRole("region", { name: "Most similar papers" });
    expect(within(similar).getByRole("link", { name: /Sparse Updates/ }).getAttribute("href")).toBe("/papers/28");
    expect(within(similar).getByText("Shared: medical imaging, hospitals")).toBeTruthy();
    expect(within(similar).getByText(/Wording 0.41 · meaning 0.55/)).toBeTruthy();

    const communities = screen.getByRole("region", { name: "Research communities it fits" });
    expect(within(communities).getByRole("link", { name: "Federated Learning + Clinical Data" }).getAttribute("href")).toBe("/communities/3");
    expect(within(communities).getByText("62%")).toBeTruthy();
    expect(within(communities).getByText("9 of 12")).toBeTruthy();

    const researchers = screen.getByRole("region", { name: "Researchers working on this" });
    expect(within(researchers).getByRole("link", { name: "Priya Nair" }).getAttribute("href")).toBe("/authors/11");
    expect(within(researchers).getAllByText("Bridge")).toHaveLength(1);
    expect(within(researchers).getByText(/conflicts of interest/)).toBeTruthy();

    const venues = screen.getByRole("region", { name: "Where similar work appears" });
    expect(within(venues).getByRole("link", { name: "Workshop on Example Health Informatics" }).getAttribute("href")).toBe("/venues/4");
    expect(within(venues).getByText(/3 close papers · 50%/)).toBeTruthy();

    const topics = screen.getByRole("region", { name: "Topics and trends" });
    expect(within(topics).getByText("Emerging")).toBeTruthy();

    const novelty = screen.getByRole("region", { name: "Novelty and gaps" });
    expect(within(novelty).getByText("13th percentile")).toBeTruthy();
    expect(within(novelty).getByText("quantum hedgehog routing")).toBeTruthy();
    expect(screen.queryByText(/The corpus has changed/)).toBeNull();
  });

  it("flags a stale report and re-runs it", async () => {
    const fetchMock = vi.fn((_: RequestInfo | URL, init?: RequestInit) =>
      json(init?.method === "POST" ? report({ stale: false, corpus: { papers: 150, max_paper_id: 150 } }) : report({ stale: true })),
    );
    vi.stubGlobal("fetch", fetchMock);
    renderReport();
    expect(await screen.findByText(/The corpus has changed since this analysis/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Re-run against the current corpus" }));
    await waitFor(() => expect(screen.queryByText(/The corpus has changed/)).toBeNull());
    expect(screen.getByText(/compared with 150 corpus papers/)).toBeTruthy();
    const [url] = fetchMock.mock.calls[1] as unknown as [URL];
    expect(String(url)).toMatch(/\/reanalyse$/);
  });

  it("hides the wording/meaning split for a lexical-only report", async () => {
    const r = report();
    vi.stubGlobal("fetch", vi.fn(() => json({ ...r, similar: r.similar.map((p) => ({ ...p, semantic: null })) })));
    renderReport();
    await screen.findByRole("region", { name: "Most similar papers" });
    expect(screen.queryByText(/Wording/)).toBeNull();
  });

  it("says not found for a missing or someone else's id", async () => {
    vi.stubGlobal("fetch", vi.fn(() => json({ detail: "Manuscript not found" }, 404)));
    renderReport();
    expect(await screen.findByRole("heading", { name: "Manuscript not found" })).toBeTruthy();
  });

  it("explains an unmeasured novelty when the corpus is empty", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(() =>
        json(
          report({
            similar: [],
            topics: [],
            communities: [],
            authors: [],
            venues: [],
            novelty: { crowdedness: null, percentile: null, band: null, gaps: [], absent_keyword_share: 0 },
          }),
        ),
      ),
    );
    renderReport();
    expect(await screen.findByText(/Not measured/)).toBeTruthy();
    expect(screen.getByText(/No corpus paper shares terms/)).toBeTruthy();
    expect(screen.getByText(/matches no existing topic/)).toBeTruthy();
    expect(screen.getByText(/No research community/)).toBeTruthy();
    expect(screen.getByText(/No researchers found/)).toBeTruthy();
    expect(screen.getByText(/no recorded venue/)).toBeTruthy();
  });
});

describe("ManuscriptsPage", () => {
  beforeEach(() => vi.unstubAllGlobals());
  afterEach(() => vi.unstubAllGlobals());

  it("lists the caller's analyses", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(() =>
        json({
          items: [{ id: "b".repeat(32), title: "Draft one", created_at: "2026-11-23T10:00:00Z", analysed_at: "2026-11-23T10:00:00Z", source_kind: "docx", top_keywords: ["medical imaging", "clinical data"] }],
          total: 1,
          limit: 10,
          offset: 0,
        }),
      ),
    );
    render(
      <MemoryRouter>
        <ManuscriptsPage />
      </MemoryRouter>,
    );
    const link = await screen.findByRole("link", { name: "Draft one" });
    expect(link.getAttribute("href")).toBe(`/manuscripts/${"b".repeat(32)}`);
    expect(screen.getByText(/Word · .* · medical imaging, clinical data/)).toBeTruthy();
  });

  it("has an empty state", async () => {
    vi.stubGlobal("fetch", vi.fn(() => json({ items: [], total: 0, limit: 10, offset: 0 })));
    render(
      <MemoryRouter>
        <ManuscriptsPage />
      </MemoryRouter>,
    );
    expect(await screen.findByText("Nothing analysed yet.")).toBeTruthy();
  });
});
