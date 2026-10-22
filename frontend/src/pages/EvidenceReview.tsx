import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { apiFetch, apiFetchBlob } from "../api/client";

interface PendingEvidence {
  id: string;
  directive_id: string;
  directive_text: string;
  case_id: string;
  case_number: string;
  department: string;
  sequence: number;
  original_filename: string;
  sha256: string;
  size_bytes: number;
  submitted_at: string;
}

interface PendingDeadlineAmendment {
  id: string;
  directive_id: string;
  directive_text: string;
  case_id: string;
  case_number: string;
  current_deadline: string | null;
  proposed_deadline: string | null;
  change_type: string;
  source: string;
  basis: string;
  request_reason: string;
  proposed_at: string;
}

export function EvidenceReview() {
  const queryClient = useQueryClient();
  const [reasons, setReasons] = useState<Record<string, string>>({});
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [pdfUrls, setPdfUrls] = useState<Record<string, string>>({});
  const pdfUrlRef = useRef<Record<string, string>>({});
  const [deadlineReasons, setDeadlineReasons] = useState<Record<string, string>>({});
  const [deadlineErrors, setDeadlineErrors] = useState<Record<string, string>>({});
  const q = useQuery({
    queryKey: ["pending-evidence"],
    queryFn: () => apiFetch<{ items: PendingEvidence[] }>("/api/evidence/pending")
  });
  const deadlineQuery = useQuery({
    queryKey: ["pending-deadline-amendments"],
    queryFn: () => apiFetch<{ items: PendingDeadlineAmendment[] }>("/api/deadline-amendments/pending")
  });

  useEffect(
    () => () => Object.values(pdfUrlRef.current).forEach((url) => URL.revokeObjectURL(url)),
    []
  );

  async function viewPdf(evidenceId: string) {
    if (pdfUrls[evidenceId]) {
      setPdfUrls((current) => {
        URL.revokeObjectURL(current[evidenceId]);
        delete pdfUrlRef.current[evidenceId];
        const next = { ...current };
        delete next[evidenceId];
        return next;
      });
      return;
    }
    try {
      const blob = await apiFetchBlob(`/api/evidence/${evidenceId}/pdf`);
      const url = URL.createObjectURL(blob);
      pdfUrlRef.current[evidenceId] = url;
      setPdfUrls((current) => ({ ...current, [evidenceId]: url }));
    } catch {
      setErrors((current) => ({ ...current, [evidenceId]: "Unable to load evidence PDF." }));
    }
  }

  async function decide(item: PendingEvidence, action: "approved" | "rejected" | "correction_requested") {
    const reason = (reasons[item.id] ?? "").trim();
    if (reason.length < 3) {
      setErrors((current) => ({ ...current, [item.id]: "A decision reason of at least 3 characters is required." }));
      return;
    }
    setErrors((current) => ({ ...current, [item.id]: "" }));
    try {
      await apiFetch(`/api/evidence/${item.id}/decision`, {
        method: "POST",
        body: JSON.stringify({ action, reason })
      });
      await queryClient.invalidateQueries({ queryKey: ["pending-evidence"] });
      await queryClient.invalidateQueries({ queryKey: ["case-detail", item.case_id] });
    } catch {
      setErrors((current) => ({ ...current, [item.id]: "The decision failed. Reload the queue and retry." }));
    }
  }

  async function decideDeadline(item: PendingDeadlineAmendment, action: "approved" | "rejected") {
    const reason = (deadlineReasons[item.id] ?? "").trim();
    if (reason.length < 3) {
      setDeadlineErrors((current) => ({ ...current, [item.id]: "A decision reason of at least 3 characters is required." }));
      return;
    }
    setDeadlineErrors((current) => ({ ...current, [item.id]: "" }));
    try {
      await apiFetch(`/api/deadline-amendments/${item.id}/decision`, {
        method: "POST",
        body: JSON.stringify({ action, reason })
      });
      await queryClient.invalidateQueries({ queryKey: ["pending-deadline-amendments"] });
      await queryClient.invalidateQueries({ queryKey: ["case-detail", item.case_id] });
      await queryClient.invalidateQueries({ queryKey: ["deadline-history", item.directive_id] });
    } catch {
      setDeadlineErrors((current) => ({ ...current, [item.id]: "The deadline decision failed. Reload and retry." }));
    }
  }

  return (
    <section className="max-w-5xl mx-auto space-y-4">
      <header>
        <h1 className="text-xl font-semibold">Evidence review</h1>
        <p className="mt-1 text-sm text-slate-400">
          Review the submission and record a reasoned decision. Approval is the only path to compliant status.
        </p>
      </header>
      {q.isLoading ? <div className="text-sm text-slate-400">Loading pending evidence…</div> : null}
      {q.isError ? <div className="text-sm text-risk-overdue">Unable to load the review queue.</div> : null}
      {q.data?.items.map((item) => (
        <article key={item.id} className="border border-slate-800 rounded-xl bg-slate-950/30 p-4 space-y-3">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <div className="font-semibold text-slate-100">{item.directive_text}</div>
              <div className="mt-1 text-xs text-slate-400">
                Case <Link className="text-saffron hover:underline" to={`/cases/${item.case_id}`}>{item.case_number}</Link>
                {" · "}{item.department} · Evidence {item.sequence} · {item.original_filename}
              </div>
              <div className="mt-1 text-xs font-mono text-slate-500 break-all">SHA-256: {item.sha256}</div>
            </div>
            <button
              className="px-3 py-1.5 rounded-md bg-slate-800 hover:bg-slate-700 text-sm"
              onClick={() => void viewPdf(item.id)}
            >
              {pdfUrls[item.id] ? "Hide PDF" : "View verified PDF"}
            </button>
          </div>
          {pdfUrls[item.id] ? (
            <iframe title={`Evidence ${item.sequence}`} src={pdfUrls[item.id]} className="w-full h-[32rem] border border-slate-800 rounded-md" />
          ) : null}
          <div className="text-xs text-slate-500">
            Submitted {new Date(item.submitted_at).toLocaleString()} · {Math.ceil(item.size_bytes / 1024)} KB
          </div>
          <label className="block">
            <span className="text-xs text-slate-400">Decision reason (required)</span>
            <textarea
              className="mt-1 w-full min-h-20 bg-slate-900 border border-slate-800 rounded-md px-3 py-2 text-sm"
              value={reasons[item.id] ?? ""}
              onChange={(event) => setReasons((current) => ({ ...current, [item.id]: event.target.value }))}
              maxLength={2000}
            />
          </label>
          <div className="flex flex-wrap gap-2">
            <button className="px-3 py-1.5 rounded-md bg-saffron text-slate-950 font-semibold text-sm" onClick={() => void decide(item, "approved")}>
              Approve compliance
            </button>
            <button className="px-3 py-1.5 rounded-md border border-risk-overdue/50 text-risk-overdue text-sm" onClick={() => void decide(item, "rejected")}>
              Reject evidence
            </button>
            <button className="px-3 py-1.5 rounded-md border border-risk-watch/50 text-risk-watch text-sm" onClick={() => void decide(item, "correction_requested")}>
              Request correction
            </button>
          </div>
          {errors[item.id] ? <div className="text-xs text-risk-overdue">{errors[item.id]}</div> : null}
        </article>
      ))}
      {q.data?.items.length === 0 ? (
        <div className="rounded-xl border border-slate-800 p-6 text-center text-sm text-slate-400">No evidence is awaiting review.</div>
      ) : null}

      <section className="space-y-3 pt-4">
        <div>
          <h2 className="text-lg font-semibold">Deadline changes awaiting review</h2>
          <p className="mt-1 text-sm text-slate-400">Approved changes update the active deadline and recalculate risk.</p>
        </div>
        {deadlineQuery.isLoading ? <div className="text-sm text-slate-400">Loading deadline requests…</div> : null}
        {deadlineQuery.isError ? <div className="text-sm text-risk-overdue">Unable to load deadline requests.</div> : null}
        {deadlineQuery.data?.items.map((item) => (
          <article key={item.id} className="border border-slate-800 rounded-xl bg-slate-950/30 p-4 space-y-3">
            <div className="font-semibold">{item.directive_text}</div>
            <div className="text-xs text-slate-400">
              Case <Link className="text-saffron hover:underline" to={`/cases/${item.case_id}`}>{item.case_number}</Link>
              {" · "}{item.change_type} · {item.current_deadline ?? "Open"} → {item.proposed_deadline ?? "Open"}
            </div>
            <div className="text-sm text-slate-300">Source: {item.source}</div>
            <div className="text-sm text-slate-300">Calculation basis: {item.basis}</div>
            <div className="text-sm text-slate-300">Request reason: {item.request_reason}</div>
            <label className="block">
              <span className="text-xs text-slate-400">Decision reason (required)</span>
              <textarea
                className="mt-1 w-full min-h-20 bg-slate-900 border border-slate-800 rounded-md px-3 py-2 text-sm"
                value={deadlineReasons[item.id] ?? ""}
                onChange={(event) => setDeadlineReasons((current) => ({ ...current, [item.id]: event.target.value }))}
                maxLength={2000}
              />
            </label>
            <div className="flex gap-2">
              <button className="px-3 py-1.5 rounded-md bg-saffron text-slate-950 font-semibold text-sm" onClick={() => void decideDeadline(item, "approved")}>Approve amendment</button>
              <button className="px-3 py-1.5 rounded-md border border-risk-overdue/50 text-risk-overdue text-sm" onClick={() => void decideDeadline(item, "rejected")}>Reject amendment</button>
            </div>
            {deadlineErrors[item.id] ? <div className="text-xs text-risk-overdue">{deadlineErrors[item.id]}</div> : null}
          </article>
        ))}
        {deadlineQuery.data?.items.length === 0 ? (
          <div className="rounded-xl border border-slate-800 p-6 text-center text-sm text-slate-400">No deadline changes are awaiting review.</div>
        ) : null}
      </section>
    </section>
  );
}
