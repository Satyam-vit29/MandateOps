import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { apiFetch, apiFetchBlob } from "../api/client";
import type {
  DashboardSummary,
  DepartmentAccountabilityReport,
  Directive,
  RiskLevel,
} from "../types/api";
import { TimelineAlert } from "../components/TimelineAlert";
import { ContemptRadar } from "../components/ContemptRadar";

type RadarRow = {
  case_id: string;
  case_number: string;
  court_name: string;
  directive: Directive;
};

function StatCard({
  label,
  count,
  colorClass
}: {
  label: string;
  count: number;
  colorClass: string;
}) {
  return (
    <div className="border border-slate-800 rounded-xl bg-white text-slate-900 p-4">
      <div className="text-xs font-semibold text-slate-600">{label}</div>
      <div className={`mt-2 text-3xl font-bold ${colorClass}`}>{count}</div>
    </div>
  );
}

export function Dashboard() {
  const [selectedDepartment, setSelectedDepartment] = useState("all");
  const [selectedRisk, setSelectedRisk] = useState<RiskLevel | "all">("all");
  const [deadlineFrom, setDeadlineFrom] = useState("");
  const [deadlineTo, setDeadlineTo] = useState("");
  const [downloadError, setDownloadError] = useState<string | null>(null);

  const summary = useQuery({
    queryKey: ["dashboard-summary"],
    queryFn: () => apiFetch<DashboardSummary>("/api/dashboard/summary"),
    retry: false,
  });

  const directives = useQuery({
    queryKey: ["dashboard-directives"],
    queryFn: () => apiFetch<{ items: RadarRow[] }>("/api/dashboard/directives?limit=50&page=1"),
    retry: false,
  });
  const reportParams = new URLSearchParams();
  if (selectedDepartment !== "all") reportParams.set("department", selectedDepartment);
  if (selectedRisk !== "all") reportParams.set("risk_level", selectedRisk);
  if (deadlineFrom) reportParams.set("deadline_from", deadlineFrom);
  if (deadlineTo) reportParams.set("deadline_to", deadlineTo);
  const reportQuery = reportParams.toString();
  const accountability = useQuery({
    queryKey: [
      "department-accountability",
      selectedDepartment,
      selectedRisk,
      deadlineFrom,
      deadlineTo,
    ],
    queryFn: () =>
      apiFetch<DepartmentAccountabilityReport>(
        `/api/dashboard/accountability${reportQuery ? `?${reportQuery}` : ""}`
      ),
    retry: false,
  });

  const s = summary.data;
  const rows = directives.data?.items ?? [];
  const [showAllTypes, setShowAllTypes] = useState(false);
  const report = accountability.data;

  const visibleRows = (showAllTypes
    ? rows
    : rows.filter((r) => !r.directive.directive_type || r.directive.directive_type === "government_action" || r.directive.directive_type === "ongoing_injunction")
  ).filter((r) =>
    selectedDepartment === "all" || r.directive.owner_department === selectedDepartment
  ).filter((r) =>
    selectedRisk === "all" || r.directive.risk_level === selectedRisk
  );
  const departments = Array.from(
    new Set(rows.map((row) => row.directive.owner_department).filter((value): value is string => !!value))
  ).sort();

  const t0 = visibleRows.filter((r) => r.directive.risk_level === "overdue").length;
  const t3 = visibleRows.filter((r) => r.directive.risk_level === "critical").length;

  async function downloadReport(format: "csv" | "pdf") {
    setDownloadError(null);
    try {
      const params = new URLSearchParams();
      if (selectedDepartment !== "all") params.set("department", selectedDepartment);
      if (selectedRisk !== "all") params.set("risk_level", selectedRisk);
      if (deadlineFrom) params.set("deadline_from", deadlineFrom);
      if (deadlineTo) params.set("deadline_to", deadlineTo);
      const query = params.toString();
      const blob = await apiFetchBlob(
        `/api/dashboard/accountability/export.${format}${query ? `?${query}` : ""}`,
        format === "csv" ? "text/csv" : "application/pdf"
      );
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = `department-accountability.${format}`;
      anchor.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (error) {
      setDownloadError(error instanceof Error ? error.message : "Report download failed");
    }
  }

  return (
    <div className="space-y-4">
      <div className="flex items-end justify-between">
        <div>
          <div className="text-xl font-semibold">Dashboard</div>
          <div className="text-xs text-slate-400">
            Read-only compliance tracking overlay for CCMS-linked cases
          </div>
        </div>
        <div className="text-xs text-slate-400">Data is auditable and append-only</div>
      </div>

      <TimelineAlert t3={t3} t0={t0} />

      <div className="grid grid-cols-1 md:grid-cols-5 gap-3">
        <StatCard label="Overdue" count={s?.overdue_count ?? 0} colorClass="text-risk-overdue" />
        <StatCard label="Critical" count={s?.critical_count ?? 0} colorClass="text-risk-critical" />
        <StatCard label="Due Soon" count={s?.due_soon_count ?? 0} colorClass="text-risk-dueSoon" />
        <StatCard label="Watch" count={s?.watch_count ?? 0} colorClass="text-risk-watch" />
        <StatCard label="Compliant" count={s?.compliant_count ?? 0} colorClass="text-risk-compliant" />
      </div>

      <section className="border border-slate-800 rounded-xl bg-slate-950/30 p-4 space-y-4">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <h2 className="text-sm font-semibold">Department accountability</h2>
            <p className="text-xs text-slate-400">
              Overdue and upcoming directives, pending verification wait, and unresolved evidence.
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            <label className="text-xs text-slate-400">
              Department
              <select
                className="ml-2 bg-slate-900 border border-slate-700 rounded px-2 py-1.5 text-slate-200"
                value={selectedDepartment}
                onChange={(event) => setSelectedDepartment(event.target.value)}
              >
                <option value="all">All departments</option>
                {departments.map((department) => (
                  <option key={department} value={department}>{department}</option>
                ))}
              </select>
            </label>
            <label className="text-xs text-slate-400">
              Risk
              <select
                className="ml-2 bg-slate-900 border border-slate-700 rounded px-2 py-1.5 text-slate-200"
                value={selectedRisk}
                onChange={(event) => setSelectedRisk(event.target.value as RiskLevel | "all")}
              >
                <option value="all">All risk</option>
                <option value="overdue">Overdue</option>
                <option value="critical">Critical</option>
                <option value="due_soon">Due soon</option>
                <option value="watch">Watch</option>
                <option value="compliant">Compliant</option>
              </select>
            </label>
            <label className="text-xs text-slate-400">
              Deadline from
              <input
                className="ml-2 bg-slate-900 border border-slate-700 rounded px-2 py-1.5 text-slate-200"
                type="date"
                value={deadlineFrom}
                onChange={(event) => setDeadlineFrom(event.target.value)}
              />
            </label>
            <label className="text-xs text-slate-400">
              Deadline to
              <input
                className="ml-2 bg-slate-900 border border-slate-700 rounded px-2 py-1.5 text-slate-200"
                type="date"
                value={deadlineTo}
                onChange={(event) => setDeadlineTo(event.target.value)}
              />
            </label>
          </div>
        </div>

        {report?.as_of && (
          <div className="text-xs text-slate-400">
            As of {new Date(report.as_of).toLocaleString()}
            <span className="ml-2 text-slate-600">Timestamp included in both exports.</span>
          </div>
        )}
        <div className="flex gap-2">
          <button
            className="px-3 py-1.5 rounded-md bg-saffron text-slate-950 text-xs font-semibold"
            onClick={() => void downloadReport("csv")}
          >
            Export filtered CSV
          </button>
          <button
            className="px-3 py-1.5 rounded-md border border-slate-700 text-slate-200 text-xs"
            onClick={() => void downloadReport("pdf")}
          >
            Export filtered PDF
          </button>
        </div>
        {downloadError && <div className="text-xs text-risk-overdue">{downloadError}</div>}
        {accountability.isLoading && <div className="text-xs text-slate-400">Loading department report…</div>}
        {accountability.isError && (
          <div className="text-xs text-risk-overdue">Unable to load department accountability data.</div>
        )}
        {report && (
          <>
            <div className="overflow-x-auto">
              <table className="min-w-full text-xs">
                <thead className="text-slate-400 border-b border-slate-800">
                  <tr>
                    <th className="px-2 py-2 text-left">Department</th>
                    <th className="px-2 py-2 text-right">Overdue</th>
                    <th className="px-2 py-2 text-right">Upcoming ≤30d</th>
                    <th className="px-2 py-2 text-right">Avg verification wait (h)</th>
                    <th className="px-2 py-2 text-right">Unresolved evidence</th>
                  </tr>
                </thead>
                <tbody>
                  {report.departments.map((item) => (
                    <tr key={item.department} className="border-b border-slate-900">
                      <td className="px-2 py-2 text-slate-200">{item.department}</td>
                      <td className="px-2 py-2 text-right">{item.overdue_count}</td>
                      <td className="px-2 py-2 text-right">{item.upcoming_count}</td>
                      <td className="px-2 py-2 text-right">{item.verification_waiting_hours ?? "—"}</td>
                      <td className="px-2 py-2 text-right">{item.unresolved_evidence_count}</td>
                    </tr>
                  ))}
                  {report.departments.length === 0 && (
                    <tr><td className="px-2 py-3 text-slate-500" colSpan={5}>No matching departments.</td></tr>
                  )}
                </tbody>
              </table>
            </div>
            <div className="overflow-x-auto">
              <table className="min-w-full text-xs">
                <thead className="text-slate-400 border-b border-slate-800">
                  <tr>
                    <th className="px-2 py-2 text-left">Department</th>
                    <th className="px-2 py-2 text-left">Case</th>
                    <th className="px-2 py-2 text-left">Directive</th>
                    <th className="px-2 py-2 text-left">Deadline</th>
                    <th className="px-2 py-2 text-right">Unresolved evidence</th>
                  </tr>
                </thead>
                <tbody>
                  {report.items.map((item) => (
                    <tr key={item.directive_id} className="border-b border-slate-900">
                      <td className="px-2 py-2">{item.department}</td>
                      <td className="px-2 py-2">
                        <Link className="text-saffron hover:underline" to={item.case_url}>
                          {item.case_number}
                        </Link>
                      </td>
                      <td className="px-2 py-2 max-w-md truncate">{item.directive_text}</td>
                      <td className="px-2 py-2">{item.deadline ?? "—"}</td>
                      <td className="px-2 py-2 text-right">{item.unresolved_evidence_count}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}
      </section>

      <ContemptRadar
        rows={visibleRows}
        showAllTypes={showAllTypes}
        onToggleTypes={() => setShowAllTypes((v) => !v)}
        department={selectedDepartment}
        onDepartmentChange={setSelectedDepartment}
        risk={selectedRisk}
        onRiskChange={setSelectedRisk}
        onExportCsv={() => void downloadReport("csv")}
        onExportPdf={() => void downloadReport("pdf")}
      />

      {(summary.isLoading || directives.isLoading) && (
        <div className="text-sm text-slate-400">Loading dashboard data…</div>
      )}
      {(summary.isError || directives.isError) && (
        <div className="text-sm text-risk-overdue">
          Unable to load dashboard data. Check backend connectivity and authentication.
        </div>
      )}
    </div>
  );
}
