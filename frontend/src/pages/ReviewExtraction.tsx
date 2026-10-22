import { useMemo, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { apiFetch } from "../api/client";
import type { Directive } from "../types/api";
import { DirectiveCard } from "../components/DirectiveCard";
import { PDFViewer } from "../components/PDFViewer";

type ReviewResponse = {
  case: {
    id: string;
    case_number: string;
    court_name: string;
    judgment_date?: string | null;
    status: string;
  };
  directives: Directive[];
};

type ExtractionRun = {
  id: string;
  run_number: number;
  status: "queued" | "running" | "succeeded" | "failed";
  model_name: string;
  model_version: string;
  prompt_version: string;
  error_message: string | null;
  created_at: string;
  accepted_fields: {
    directive_id: string;
    field_name: string;
    old_value: unknown;
    accepted_value: unknown;
    reason: string;
    accepted_at: string;
  }[];
  result_data: {
    directives?: Partial<Directive>[];
  } | null;
};

type ExtractionField =
  | "directive_text"
  | "source_paragraph"
  | "confidence_score"
  | "owner_designation"
  | "owner_department"
  | "deadline"
  | "deadline_basis"
  | "requires_human_review"
  | "directive_type"
  | "is_enforceable"
  | "legal_confidence"
  | "deadline_convention"
  | "notes";

export function ReviewExtraction() {
  const { caseId } = useParams();
  const nav = useNavigate();
  const [draft, setDraft] = useState<Record<string, Directive>>({});
  const [showAll, setShowAll] = useState(false);
  const [showPdf, setShowPdf] = useState(true);
  const [verificationReason, setVerificationReason] = useState("");
  const [verificationError, setVerificationError] = useState<string | null>(null);
  const [selectedRunId, setSelectedRunId] = useState("");
  const [candidateIndices, setCandidateIndices] = useState<Record<string, string>>({});
  const [fieldReason, setFieldReason] = useState("");
  const [extractionError, setExtractionError] = useState<string | null>(null);

  const q = useQuery({
    queryKey: ["case-review", caseId],
    queryFn: () => apiFetch<ReviewResponse>(`/api/cases/${caseId}/review`),
    enabled: !!caseId
  });
  const runsQuery = useQuery({
    queryKey: ["case-extraction-runs", caseId],
    queryFn: () => apiFetch<{ items: ExtractionRun[] }>(`/api/cases/${caseId}/extraction-runs`),
    enabled: !!caseId,
    refetchInterval: (query) =>
      query.state.data?.items.some((run) => run.status === "queued" || run.status === "running")
        ? 3000
        : false,
  });

  const directives = useMemo(() => q.data?.directives ?? [], [q.data?.directives]);
  const merged = useMemo(() => {
    return directives.map((d) => draft[d.id] ?? d);
  }, [directives, draft]);

  const visible = useMemo(() => {
    if (showAll) return merged;
    return merged.filter((d) => {
      const t = d.directive_type;
      return !t ||
             t === "government_action" ||
             t === "administrative" ||
             t === "financial" ||
             t === "ongoing_injunction";
    });
  }, [merged, showAll]);

  const unresolved = visible.filter((d) => d.requires_human_review).length;
  const canPublish = merged.length > 0;

  function markAllReviewed() {
    const updates: Record<string, Directive> = {};
    directives.forEach((d) => {
      updates[d.id] = { ...(draft[d.id] ?? d), requires_human_review: false };
    });
    setDraft((prev) => ({ ...prev, ...updates }));
  }

  const caseInfo = q.data?.case;
  const selectedRun =
    runsQuery.data?.items.find((run) => run.id === selectedRunId) ??
    runsQuery.data?.items[0];
  const latestRun = runsQuery.data?.items[0];
  const canReprocess =
    caseInfo?.status === "pending_review" ||
    (caseInfo?.status === "processing" && latestRun?.status === "failed");

  async function reprocessExtraction() {
    setExtractionError(null);
    try {
      const response = await apiFetch<{ id: string }>(
        `/api/cases/${caseId}/extraction-runs/reprocess`,
        { method: "POST" }
      );
      setSelectedRunId(response.id);
      await runsQuery.refetch();
    } catch (error) {
      setExtractionError(error instanceof Error ? error.message : "Unable to start extraction");
    }
  }

  async function acceptField(directive: Directive, candidateIndex: number, field: ExtractionField) {
    setExtractionError(null);
    try {
      await apiFetch(`/api/cases/${caseId}/extraction-runs/${selectedRun?.id}/accept-field`, {
        method: "POST",
        body: JSON.stringify({
          directive_id: directive.id,
          candidate_index: candidateIndex,
          field_name: field,
          reason: fieldReason.trim(),
        }),
      });
      await Promise.all([q.refetch(), runsQuery.refetch()]);
    } catch (error) {
      setExtractionError(error instanceof Error ? error.message : "Unable to accept extraction field");
    }
  }

  return (
    <div className="h-[calc(100vh-3rem)] flex flex-col gap-0">
      {/* ── Top bar ─────────────────────────────────────────────────────── */}
      <div className="flex items-center justify-between px-4 py-3 border-b border-slate-800 bg-[#0B1222] shrink-0">
        <div>
          <div className="text-base font-semibold">
            Review Extraction
            {caseInfo && (
              <span className="ml-2 text-xs font-mono text-slate-400">
                {caseInfo.case_number} · {caseInfo.court_name}
              </span>
            )}
          </div>
          <div className="text-xs text-slate-500 mt-0.5">
            Approve only after all flagged directives are resolved.
          </div>
        </div>

        <div className="flex items-center gap-2">
          <button
            className={`px-3 py-1.5 rounded-md text-xs border transition-colors ${
              showPdf
                ? "bg-slate-700 border-slate-600 text-slate-200"
                : "bg-slate-900 border-slate-700 text-slate-400"
            }`}
            onClick={() => setShowPdf((v) => !v)}
          >
            {showPdf ? "Hide PDF" : "Show PDF"}
          </button>
          <button
            className={`px-3 py-1.5 rounded-md text-xs border transition-colors ${
              showAll
                ? "bg-slate-700 border-slate-600 text-slate-200"
                : "bg-slate-900 border-slate-700 text-slate-400"
            }`}
            onClick={() => setShowAll((v) => !v)}
          >
            {showAll ? "Govt actions only" : "Show all types"}
          </button>
          {unresolved > 0 && (
            <button
              className="px-3 py-1.5 rounded-md bg-slate-800 hover:bg-slate-700 text-xs border border-slate-700"
              onClick={markAllReviewed}
            >
              Mark all reviewed
            </button>
          )}
          <div className="flex items-center gap-2">
            <input
              className="w-56 bg-slate-900 border border-slate-700 rounded-md px-3 py-2 text-xs"
              aria-label="Verification reason"
              placeholder="Verification reason (required)"
              value={verificationReason}
              onChange={(event) => setVerificationReason(event.target.value)}
              maxLength={2000}
            />
            <button
              disabled={!canPublish || verificationReason.trim().length < 3}
              className="px-4 py-2 rounded-md bg-saffron text-slate-950 text-sm font-semibold disabled:opacity-40 hover:brightness-95"
              onClick={async () => {
                setVerificationError(null);
                try {
                  await apiFetch(`/api/cases/${caseId}/verify`, {
                    method: "POST",
                    body: JSON.stringify({ directives: merged, reason: verificationReason.trim() })
                  });
                  nav(`/cases/${caseId}`, { replace: true });
                } catch {
                  setVerificationError("Verification failed. Reload the case and resolve any outstanding review.");
                }
              }}
            >
              Verify & Publish
            </button>
          </div>
        </div>
      </div>

      {/* ── Main content ─────────────────────────────────────────────────── */}
      <div className={`flex-1 min-h-0 grid gap-4 p-4 ${showPdf ? "lg:grid-cols-3" : "grid-cols-1"}`}>
        {verificationError ? (
          <div className="lg:col-span-3 text-sm text-risk-overdue">{verificationError}</div>
        ) : null}

        {/* PDF panel — col-span-1, hidden when toggled off */}
        {showPdf && (
          <div className="lg:col-span-1 border border-slate-800 rounded-xl bg-slate-950/30 overflow-hidden hidden lg:block">
            <PDFViewer caseId={caseId!} />
          </div>
        )}

        {/* Directives panel — col-span-2 when PDF visible, full width otherwise */}
        <div className={`${showPdf ? "lg:col-span-2" : "col-span-1"} flex flex-col min-h-0`}>
          {!q.data && q.isLoading && (
            <div className="text-sm text-slate-400 py-4 text-center">Loading extraction…</div>
          )}
          {q.isError && (
            <div className="text-sm text-risk-overdue py-4 text-center">
              Unable to load extraction. Check backend connectivity.
            </div>
          )}

          <div className="flex-1 overflow-auto">
            <div className="max-w-3xl mx-auto w-full space-y-3 pb-4">
              <section className="border border-slate-800 rounded-xl bg-slate-950/50 p-4 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <h2 className="text-sm font-semibold">Versioned AI extraction</h2>
                    <p className="text-xs text-slate-400">
                      Reprocessing creates a separate run. Results do not replace reviewed fields automatically.
                    </p>
                  </div>
                  <button
                    className="px-3 py-1.5 rounded-md bg-slate-800 border border-slate-700 text-xs disabled:opacity-40"
                    onClick={reprocessExtraction}
                    disabled={!canReprocess}
                  >
                    {caseInfo?.status === "processing" ? "Retry extraction" : "Reprocess judgment"}
                  </button>
                </div>
                {runsQuery.data?.items.length ? (
                  <div className="space-y-2">
                    <select
                      className="bg-slate-900 border border-slate-700 rounded-md px-2 py-1.5 text-xs"
                      value={selectedRun?.id ?? ""}
                      onChange={(event) => setSelectedRunId(event.target.value)}
                    >
                      {runsQuery.data.items.map((run) => (
                        <option key={run.id} value={run.id}>
                          Run {run.run_number} · {run.status} · {run.model_version}
                        </option>
                      ))}
                    </select>
                    {selectedRun?.error_message && (
                      <div className="text-xs text-risk-overdue">{selectedRun.error_message}</div>
                    )}
                    {selectedRun?.status === "succeeded" && (
                      <>
                        <div className="text-xs text-slate-500">
                          {selectedRun.model_name} / {selectedRun.prompt_version}
                        </div>
                        {!!selectedRun.accepted_fields.length && (
                          <details className="text-xs text-slate-400">
                            <summary className="cursor-pointer">Accepted field history ({selectedRun.accepted_fields.length})</summary>
                            <ul className="mt-2 space-y-1">
                              {selectedRun.accepted_fields.map((decision, index) => (
                                <li key={`${decision.directive_id}-${decision.field_name}-${index}`}>
                                  {decision.field_name}: {String(decision.old_value ?? "—")} →{" "}
                                  {String(decision.accepted_value ?? "—")} · {decision.reason}
                                </li>
                              ))}
                            </ul>
                          </details>
                        )}
                        <input
                          className="w-full bg-slate-900 border border-slate-700 rounded-md px-3 py-2 text-xs"
                          aria-label="Reason for accepting extraction field"
                          placeholder="Reason required to accept a candidate field"
                          value={fieldReason}
                          onChange={(event) => setFieldReason(event.target.value)}
                          maxLength={2000}
                        />
                        {(selectedRun.result_data?.directives ?? []).length === 0 && (
                          <p className="text-xs text-slate-400">This run produced no reviewable directives.</p>
                        )}
                        {merged.map((directive) => {
                          const candidateIndex = candidateIndices[directive.id] ?? "";
                          const candidate = candidateIndex
                            ? selectedRun.result_data?.directives?.[Number(candidateIndex)]
                            : undefined;
                          const fields: ExtractionField[] = [
                            "directive_text",
                            "source_paragraph",
                            "owner_designation",
                            "owner_department",
                            "deadline",
                            "deadline_basis",
                            "confidence_score",
                            "requires_human_review",
                          ];
                          return (
                            <div key={directive.id} className="border-t border-slate-800 pt-3 space-y-2">
                              <div className="text-xs font-medium text-slate-200">
                                Current directive: {directive.directive_text.slice(0, 180)}
                              </div>
                              <select
                                className="w-full bg-slate-900 border border-slate-700 rounded-md px-2 py-1.5 text-xs"
                                value={candidateIndex}
                                onChange={(event) =>
                                  setCandidateIndices((previous) => ({
                                    ...previous,
                                    [directive.id]: event.target.value,
                                  }))
                                }
                              >
                                <option value="">Choose a candidate from run {selectedRun.run_number}</option>
                                {(selectedRun.result_data?.directives ?? []).map((item, index) => (
                                  <option key={index} value={index}>
                                    Candidate {index + 1}: {(item.directive_text ?? "Untitled").slice(0, 110)}
                                  </option>
                                ))}
                              </select>
                              {candidate &&
                                fields.map((field) => {
                                  const previous = directive[field];
                                  const next = candidate[field];
                                  if (JSON.stringify(previous ?? null) === JSON.stringify(next ?? null)) return null;
                                  return (
                                    <div
                                      key={field}
                                      className="grid grid-cols-[minmax(0,1fr)_auto] gap-2 items-start bg-slate-900/70 rounded-md p-2"
                                    >
                                      <div className="min-w-0 text-xs">
                                        <div className="font-semibold text-slate-300">{field}</div>
                                        <div className="text-slate-500 break-words">Current: {String(previous ?? "—")}</div>
                                        <div className="text-slate-200 break-words">Run: {String(next ?? "—")}</div>
                                      </div>
                                      <button
                                        className="px-2 py-1 rounded bg-saffron text-slate-950 text-xs disabled:opacity-40"
                                        disabled={fieldReason.trim().length < 3}
                                        onClick={() => acceptField(directive, Number(candidateIndex), field)}
                                      >
                                        Accept field
                                      </button>
                                    </div>
                                  );
                                })}
                            </div>
                          );
                        })}
                      </>
                    )}
                  </div>
                ) : (
                  <div className="text-xs text-slate-500">No extraction runs have been recorded yet.</div>
                )}
                {extractionError && <div className="text-xs text-risk-overdue">{extractionError}</div>}
                {runsQuery.isError && (
                  <div className="text-xs text-risk-overdue">Unable to load extraction history.</div>
                )}
              </section>
              {visible.map((d) => (
                <DirectiveCard
                  key={d.id}
                  directive={d}
                  onChange={(next) => setDraft((prev) => ({ ...prev, [d.id]: next }))}
                  onJumpToParagraph={(para) => console.log("jump to", para)}
                />
              ))}
              {visible.length === 0 && q.data && (
                <div className="text-sm text-slate-400 text-center py-12">
                  No directives match the current filter.
                </div>
              )}
            </div>
          </div>

          <div className="max-w-3xl mx-auto w-full pt-2 text-xs text-slate-500 shrink-0">
            {visible.length} directive{visible.length !== 1 ? "s" : ""} shown
            {unresolved > 0 && (
              <span className="ml-2 text-risk-watch">· {unresolved} unresolved</span>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
