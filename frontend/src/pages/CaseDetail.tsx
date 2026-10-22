import { useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { apiFetch, apiFetchBlob } from "../api/client";
import { useSession } from "../api/sessionStore";
import type { CaseDetailResponse, Directive, DirectiveStatus, UserRole } from "../types/api";
import { RiskBadge } from "../components/RiskBadge";
import { AuditTrail } from "../components/AuditTrail";

interface DeadlineHistoryEntry {
  id: string;
  previous_deadline: string | null;
  proposed_deadline: string | null;
  change_type: string;
  source: string;
  basis: string;
  reason: string;
  proposed_at: string;
  status: string;
  reviewer_id: string | null;
  decision_reason: string | null;
}

interface EvidenceHistoryEntry {
  id: string;
  sequence: number;
  original_filename: string;
  sha256: string;
  size_bytes: number;
  submitted_at: string;
  action: string;
  reason: string | null;
  reviewer_id: string | null;
  decided_at: string | null;
}

function EvidenceHistory({ directiveId }: { directiveId: string }) {
  const [pdfUrl, setPdfUrl] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const evidence = useQuery({
    queryKey: ["evidence-history", directiveId],
    queryFn: () => apiFetch<{ items: EvidenceHistoryEntry[] }>(`/api/directives/${directiveId}/evidence`)
  });

  useEffect(() => () => {
    if (pdfUrl) URL.revokeObjectURL(pdfUrl);
  }, [pdfUrl]);

  async function openPdf(evidenceId: string) {
    setError(null);
    if (pdfUrl) {
      URL.revokeObjectURL(pdfUrl);
      setPdfUrl(null);
      return;
    }
    try {
      setPdfUrl(URL.createObjectURL(await apiFetchBlob(`/api/evidence/${evidenceId}/pdf`)));
    } catch {
      setError("Unable to load the evidence PDF.");
    }
  }

  return (
    <details className="mt-3 rounded-md border border-slate-800 p-3">
      <summary className="cursor-pointer text-sm font-medium text-slate-300">Evidence submission history</summary>
      {evidence.isLoading ? <div className="mt-2 text-xs text-slate-400">Loading evidence history…</div> : null}
      {evidence.isError ? <div className="mt-2 text-xs text-risk-overdue">Unable to load evidence history.</div> : null}
      <div className="mt-2 space-y-2">
        {evidence.data?.items.map((entry) => (
          <div key={entry.id} className="border-l-2 border-slate-700 pl-3 text-xs text-slate-400">
            <div className="flex flex-wrap items-center gap-2">
              <span>Submission {entry.sequence} · {entry.action} · {entry.original_filename}</span>
              <button className="text-saffron hover:underline" onClick={() => void openPdf(entry.id)}>View PDF</button>
            </div>
            <div>SHA-256: <span className="font-mono break-all">{entry.sha256}</span></div>
            <div>Submitted {new Date(entry.submitted_at).toLocaleString()}</div>
            {entry.reviewer_id ? <div>Reviewer {entry.reviewer_id} · {entry.reason}</div> : null}
          </div>
        ))}
      </div>
      {pdfUrl ? <iframe title="Submitted compliance evidence" src={pdfUrl} className="mt-3 w-full h-96 border border-slate-800 rounded-md" /> : null}
      {error ? <div className="mt-2 text-xs text-risk-overdue">{error}</div> : null}
    </details>
  );
}

function DeadlineHistory({ directive, role }: { directive: Directive; role: UserRole | undefined }) {
  const queryClient = useQueryClient();
  const [changeType, setChangeType] = useState<"amendment" | "extension" | "stay" | "correction">("extension");
  const [proposedDeadline, setProposedDeadline] = useState("");
  const [source, setSource] = useState("");
  const [basis, setBasis] = useState("");
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);
  const isOfficer = role === "officer" || role === "admin";
  const history = useQuery({
    queryKey: ["deadline-history", directive.id],
    queryFn: () => apiFetch<{ items: DeadlineHistoryEntry[] }>(`/api/directives/${directive.id}/deadline-history`)
  });

  async function requestChange() {
    setError(null);
    if (source.trim().length < 3 || basis.trim().length < 3 || reason.trim().length < 3) {
      setError("Source, calculation basis, and reason must each be at least 3 characters.");
      return;
    }
    if (changeType !== "stay" && !proposedDeadline) {
      setError("A proposed date is required unless recording an open-ended stay.");
      return;
    }
    try {
      await apiFetch(`/api/directives/${directive.id}/deadline-amendments`, {
        method: "POST",
        body: JSON.stringify({
          proposed_deadline: proposedDeadline || null,
          change_type: changeType,
          source: source.trim(),
          basis: basis.trim(),
          reason: reason.trim()
        })
      });
      setSource("");
      setBasis("");
      setReason("");
      await queryClient.invalidateQueries({ queryKey: ["deadline-history", directive.id] });
    } catch {
      setError("The deadline request failed. There may already be a request awaiting review.");
    }
  }

  return (
    <details className="mt-3 rounded-md border border-slate-800 p-3">
      <summary className="cursor-pointer text-sm font-medium text-slate-300">Deadline history</summary>
      {history.isLoading ? <div className="mt-2 text-xs text-slate-400">Loading history…</div> : null}
      {history.isError ? <div className="mt-2 text-xs text-risk-overdue">Unable to load deadline history.</div> : null}
      <div className="mt-2 space-y-2">
        {history.data?.items.map((entry) => (
          <div key={entry.id} className="border-l-2 border-slate-700 pl-3 text-xs text-slate-400">
            <div>
              {entry.change_type}: {entry.previous_deadline ?? "Open"} → {entry.proposed_deadline ?? "Open"}
              {" · "}{entry.status}
            </div>
            <div>Source: {entry.source} · Basis: {entry.basis}</div>
            <div>Request: {entry.reason}</div>
            {entry.reviewer_id ? <div>Reviewer: {entry.reviewer_id} · {entry.decision_reason}</div> : null}
          </div>
        ))}
      </div>
      {isOfficer && directive.status !== "pending_review" ? (
        <div className="mt-4 space-y-2 border-t border-slate-800 pt-3">
          <div className="text-xs text-slate-300">Propose a deadline change (reviewer approval required)</div>
          <div className="grid gap-2 sm:grid-cols-2">
            <select
              className="bg-slate-900 border border-slate-800 rounded-md px-3 py-2 text-sm"
              value={changeType}
              onChange={(event) => setChangeType(event.target.value as typeof changeType)}
            >
              <option value="amendment">Amendment</option>
              <option value="extension">Extension</option>
              <option value="stay">Stay</option>
              <option value="correction">Correction</option>
            </select>
            <input
              className="bg-slate-900 border border-slate-800 rounded-md px-3 py-2 text-sm"
              type="date"
              value={proposedDeadline}
              onChange={(event) => setProposedDeadline(event.target.value)}
              aria-label="Proposed deadline"
            />
            <input className="bg-slate-900 border border-slate-800 rounded-md px-3 py-2 text-sm" placeholder="Source document or direction" value={source} onChange={(event) => setSource(event.target.value)} />
            <input className="bg-slate-900 border border-slate-800 rounded-md px-3 py-2 text-sm" placeholder="Calculation basis" value={basis} onChange={(event) => setBasis(event.target.value)} />
          </div>
          <textarea className="w-full min-h-16 bg-slate-900 border border-slate-800 rounded-md px-3 py-2 text-sm" placeholder="Reason" value={reason} onChange={(event) => setReason(event.target.value)} />
          <button className="px-3 py-1.5 rounded-md bg-slate-800 hover:bg-slate-700 text-sm" onClick={() => void requestChange()}>
            Request deadline review
          </button>
          {error ? <div className="text-xs text-risk-overdue">{error}</div> : null}
        </div>
      ) : null}
    </details>
  );
}

function DirectiveRow({
  directive,
  role,
  onChanged
}: {
  directive: Directive;
  role: UserRole | undefined;
  onChanged: () => void;
}) {
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);
  const officer = role === "officer" || role === "admin";
  const reviewer = role === "reviewer" || role === "admin";
  const canStart = officer && (directive.status === "verified" || directive.status === "rejected");
  const canSubmitEvidence = officer && directive.status === "in_progress";
  const canDispute =
    officer &&
    ["verified", "in_progress"].includes(directive.status);
  const canReopen =
    reviewer &&
    ["complied", "disputed"].includes(directive.status);

  async function transition(status: DirectiveStatus) {
    setError(null);
    if (reason.trim().length < 3) {
      setError("Enter a reason (at least 3 characters).");
      return;
    }
    try {
      await apiFetch(`/api/directives/${directive.id}/update-status`, {
        method: "POST",
        body: JSON.stringify({ status, reason })
      });
      setReason("");
      onChanged();
    } catch {
      setError("The status could not be changed. Reload and try again.");
    }
  }

  async function submitEvidence(file: File | undefined) {
    setError(null);
    if (!file) return;
    if (reason.trim().length < 3) {
      setError("Enter a reason (at least 3 characters).");
      return;
    }
    const form = new FormData();
    form.append("file", file);
    form.append("reason", reason);
    try {
      await apiFetch(`/api/directives/${directive.id}/evidence`, { method: "POST", body: form });
      setReason("");
      onChanged();
    } catch {
      setError("Evidence could not be submitted. Use a valid PDF under 25MB.");
    }
  }

  return (
    <div className="border border-slate-800 rounded-xl bg-slate-950/30 p-4">
      <div className="flex items-start justify-between gap-3">
        <div className="text-sm font-semibold text-slate-200">{directive.directive_text}</div>
        {directive.risk_level ? <RiskBadge level={directive.risk_level} /> : null}
      </div>
      <div className="mt-2 text-xs text-slate-400">
        Owner: <span className="text-slate-200">{directive.owner_designation}</span>
        <span className="mx-2 text-slate-700">|</span>
        Department: <span className="text-slate-200">{directive.owner_department ?? "—"}</span>
        <span className="mx-2 text-slate-700">|</span>
        Deadline: <span className="font-mono text-slate-200">{directive.deadline ?? "—"}</span>
        <span className="mx-2 text-slate-700">|</span>
        Status: <span className="font-mono text-slate-200">{directive.status}</span>
      </div>
      <DeadlineHistory directive={directive} role={role} />
      <EvidenceHistory directiveId={directive.id} />

      {(canStart || canSubmitEvidence || canDispute || canReopen) && (
        <div className="mt-3 space-y-2">
          <label className="block">
            <span className="text-xs text-slate-400">Reason for action (required)</span>
            <input
              className="mt-1 w-full bg-slate-900 border border-slate-800 rounded-md px-3 py-2 text-sm"
              value={reason}
              onChange={(event) => setReason(event.target.value)}
              minLength={3}
              maxLength={2000}
            />
          </label>
          <div className="flex flex-wrap gap-2">
            {canStart && (
              <button
                className="px-3 py-1.5 rounded-md bg-slate-800 hover:bg-slate-700 text-sm"
                onClick={() => void transition("in_progress")}
              >
                Start work
              </button>
            )}
            {canSubmitEvidence && (
              <label className="px-3 py-1.5 rounded-md bg-saffron text-slate-950 font-semibold text-sm cursor-pointer">
                Submit PDF for review
                <input
                  className="sr-only"
                  type="file"
                  accept="application/pdf,.pdf"
                  onChange={(event) => void submitEvidence(event.target.files?.[0])}
                />
              </label>
            )}
            {canDispute && (
              <button
                className="px-3 py-1.5 rounded-md border border-risk-watch/50 text-risk-watch text-sm"
                onClick={() => void transition("disputed")}
              >
                Dispute directive
              </button>
            )}
            {canReopen && (
              <button
                className="px-3 py-1.5 rounded-md border border-slate-700 text-slate-200 text-sm"
                onClick={() => void transition("in_progress")}
              >
                {directive.status === "complied" ? "Reopen compliance" : "Request correction"}
              </button>
            )}
          </div>
          {error ? <div className="text-xs text-risk-overdue">{error}</div> : null}
        </div>
      )}
    </div>
  );
}

export function CaseDetail() {
  const { caseId } = useParams();
  const session = useSession();
  const queryClient = useQueryClient();
  const q = useQuery({
    queryKey: ["case-detail", caseId],
    queryFn: () => apiFetch<CaseDetailResponse>(`/api/cases/${caseId}`),
    enabled: !!caseId
  });

  const data = q.data;

  return (
    <div className="space-y-4">
      <div className="flex items-start justify-between">
        <div>
          <div className="text-xl font-semibold">Case Detail</div>
          <div className="text-xs text-slate-400 mt-1">
            Case: <span className="font-mono">{data?.case_number ?? caseId}</span>
          </div>
        </div>
        {data ? (
          <span className="inline-flex items-center px-2 py-0.5 rounded border border-slate-700 bg-slate-900 text-xs font-semibold">
            {data.status}
          </span>
        ) : null}
      </div>

      {q.isLoading ? <div className="text-sm text-slate-400">Loading case…</div> : null}
      {q.isError ? <div className="text-sm text-risk-overdue">Unable to load case.</div> : null}

      {data ? (
        <>
          <div className="border border-slate-800 rounded-xl bg-white text-slate-900 p-4">
            <div className="text-sm font-semibold">Header</div>
            <div className="mt-2 grid grid-cols-2 gap-3 text-sm">
              <div>
                <div className="text-xs text-slate-600">Court</div>
                <div>{data.court_name}</div>
              </div>
              <div>
                <div className="text-xs text-slate-600">Judgment date</div>
                <div className="font-mono">{data.judgment_date ?? "—"}</div>
              </div>
            </div>
          </div>

          <div className="space-y-3">
            {data.directives.map((directive) => (
              <DirectiveRow
                key={directive.id}
                directive={directive}
                role={session?.role}
                onChanged={() => {
                  void queryClient.invalidateQueries({ queryKey: ["case-detail", caseId] });
                }}
              />
            ))}
          </div>

          <AuditTrail logs={data.audit_logs} />
        </>
      ) : null}
    </div>
  );
}
