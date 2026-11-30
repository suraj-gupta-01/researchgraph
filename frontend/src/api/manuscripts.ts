import { del, get, post, postForm, type Page, type Schemas } from "./client";

export type ManuscriptReport = Schemas["ManuscriptReport"];
export type ManuscriptSummary = Schemas["ManuscriptSummary"];
export type ManuscriptKeyword = Schemas["ManuscriptKeyword"];
export type SimilarPaper = Schemas["SimilarPaper"];
export type TopicPlacement = Schemas["TopicPlacement"];
export type ManuscriptNovelty = Schemas["ManuscriptNovelty"];
export type CommunityFit = Schemas["CommunityFit"];
export type ResearcherFit = Schemas["ResearcherFit"];
export type VenueFit = Schemas["VenueFit"];

/** Mirrors the backend limits (app/manuscripts/extract.py), so the form can
 * refuse early. The API enforces them regardless. */
export const MAX_UPLOAD_BYTES = 10 * 1024 * 1024;
export const MAX_TEXT_CHARS = 200_000;
export const ACCEPTED_FILES = ".pdf,.docx,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document";

export type ManuscriptInput = { file: File; title?: string } | { text: string; title?: string };

/** POST /manuscripts */
export function createManuscript(input: ManuscriptInput, signal?: AbortSignal) {
  const form = new FormData();
  if ("file" in input) form.append("file", input.file);
  else form.append("text", input.text);
  if (input.title?.trim()) form.append("title", input.title.trim());
  return postForm<ManuscriptReport>("/manuscripts", form, signal);
}

/** GET /manuscripts */
export const listManuscripts = (offset: number, limit: number, signal?: AbortSignal) =>
  get<Page<ManuscriptSummary>>("/manuscripts", { offset, limit }, signal);

/** GET /manuscripts/{id} */
export const manuscriptReport = (id: string, signal?: AbortSignal) =>
  get<ManuscriptReport>(`/manuscripts/${encodeURIComponent(id)}`, {}, signal);

/** POST /manuscripts/{id}/reanalyse */
export const reanalyseManuscript = (id: string, signal?: AbortSignal) =>
  post<ManuscriptReport>(`/manuscripts/${encodeURIComponent(id)}/reanalyse`, undefined, signal);

/** DELETE /manuscripts/{id} */
export const deleteManuscript = (id: string, signal?: AbortSignal) => del(`/manuscripts/${encodeURIComponent(id)}`, signal);

/** A readable message for an API failure, from the backend's `detail`. */
export function errorMessage(e: unknown): string {
  const detail = (e as { detail?: { detail?: unknown } })?.detail?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) return "The request was not valid.";
  return (e as Error)?.message ?? "Something went wrong.";
}
