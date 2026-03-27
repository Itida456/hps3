import { useEffect, useRef, useState } from "react";
import {
  Area,
  AreaChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

// ─── Config ──────────────────────────────────────────────────────────────────
const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
const POLL_INTERVAL_MS = 1000;
const CPU_HISTORY_POINTS = 60; // 60-second rolling window

// ─── Helpers ─────────────────────────────────────────────────────────────────
function fmtTime(isoString) {
  if (!isoString) return "—";
  return new Date(isoString).toLocaleTimeString();
}

function fmtMs(ms) {
  if (ms == null) return "—";
  return ms < 1000 ? `${ms.toFixed(0)} ms` : `${(ms / 1000).toFixed(2)} s`;
}

function statusColors(status) {
  switch (status) {
    case "healthy":
      return {
        border: "border-green-500",
        text: "text-green-400",
        bg: "bg-green-500/10",
        dot: "bg-green-400",
        label: "HEALTHY",
      };
    case "degraded":
      return {
        border: "border-yellow-500",
        text: "text-yellow-400",
        bg: "bg-yellow-500/10",
        dot: "bg-yellow-400",
        label: "DEGRADED",
      };
    case "critical":
      return {
        border: "border-red-500",
        text: "text-red-400",
        bg: "bg-red-500/10",
        dot: "bg-red-400",
        label: "CRITICAL",
      };
    case "remediating":
      return {
        border: "border-orange-400",
        text: "text-orange-400",
        bg: "bg-orange-500/10",
        dot: "bg-orange-400",
        label: "REMEDIATING",
      };
    default:
      return {
        border: "border-slate-600",
        text: "text-slate-400",
        bg: "bg-slate-500/10",
        dot: "bg-slate-400",
        label: status?.toUpperCase() ?? "UNKNOWN",
      };
  }
}

// ─── Sub-components ───────────────────────────────────────────────────────────

function StatusBanner({ status, metrics, counters }) {
  const c = statusColors(status);
  return (
    <div
      className={`flex items-center justify-between px-6 py-3 rounded-xl border ${c.border} ${c.bg} mb-6`}
    >
      <div className="flex items-center gap-3">
        <span
          className={`inline-block w-3 h-3 rounded-full ${c.dot} ${
            status === "critical" || status === "remediating"
              ? "animate-pulse-fast"
              : ""
          }`}
        />
        <span className={`text-lg font-bold tracking-widest ${c.text}`}>
          SYSTEM STATUS: {c.label}
        </span>
      </div>
      <div className="flex gap-8 text-sm text-slate-400">
        <span>
          CPU:{" "}
          <span className="text-white font-semibold">
            {metrics?.cpu_usage_percent ?? 0}%
          </span>
        </span>
        <span>
          Logs received:{" "}
          <span className="text-white font-semibold">
            {counters?.logs_received ?? 0}
          </span>
        </span>
        <span>
          Critical classified:{" "}
          <span className="text-red-400 font-semibold">
            {counters?.logs_classified_critical ?? 0}
          </span>
        </span>
        <span>
          Prometheus:{" "}
          <span
            className={
              metrics?.prometheus_reachable ? "text-green-400" : "text-red-400"
            }
          >
            {metrics?.prometheus_reachable ? "ONLINE" : "OFFLINE"}
          </span>
        </span>
      </div>
    </div>
  );
}

function RemediationAlert({ remediations }) {
  const latest = remediations?.[0];
  if (!latest) return null;

  const isNew = Date.now() - new Date(latest.completed_at).getTime() < 30_000;

  return (
    <div
      className={`rounded-xl border-2 border-orange-400 bg-orange-500/10 p-5 mb-6 ${
        isNew ? "animate-flash" : ""
      }`}
    >
      <div className="flex items-start justify-between gap-4">
        <div>
          <p className="text-orange-400 font-bold text-xl tracking-wide mb-1">
            ⚡ REMEDIATION TRIGGERED
          </p>
          <p className="text-slate-300 text-sm">
            Deployment restarted:{" "}
            <span className="text-white font-semibold">
              {latest.target_deployment}
            </span>
          </p>
          <p className="text-slate-400 text-xs mt-1 truncate max-w-2xl">
            Trigger: {latest.trigger_log_snippet}
          </p>
        </div>
        <div className="text-right shrink-0">
          <p className="text-orange-300 text-2xl font-bold">
            {latest.rca_confidence_pct}%
          </p>
          <p className="text-slate-400 text-xs">RCA confidence</p>
          <p
            className={`text-sm font-bold mt-1 ${
              latest.within_sla ? "text-green-400" : "text-red-400"
            }`}
          >
            {fmtMs(latest.total_latency_ms)} end-to-end
          </p>
          <p
            className={`text-xs ${
              latest.within_sla ? "text-green-500" : "text-red-500"
            }`}
          >
            {latest.within_sla ? "✅ Within 15s SLA" : "⚠️ Exceeded SLA"}
          </p>
        </div>
      </div>
      <div className="mt-3 flex gap-6 text-xs text-slate-500">
        <span>Triggered at: {fmtTime(latest.triggered_at)}</span>
        <span>Completed at: {fmtTime(latest.completed_at)}</span>
        <span>k8s API call: {fmtMs(latest.k8s_api_latency_ms)}</span>
      </div>
    </div>
  );
}

function CpuChart({ data }) {
  return (
    <div className="rounded-xl border border-slate-700 bg-gray-900 p-5 h-full">
      <p className="text-slate-400 text-xs uppercase tracking-widest mb-3">
        CPU Usage — payment pods (last 60s)
      </p>
      <ResponsiveContainer width="100%" height={200}>
        <AreaChart data={data} margin={{ top: 4, right: 8, left: -20, bottom: 0 }}>
          <defs>
            <linearGradient id="cpuGrad" x1="0" y1="0" x2="0" y2="1">
              <stop offset="5%" stopColor="#3b82f6" stopOpacity={0.35} />
              <stop offset="95%" stopColor="#3b82f6" stopOpacity={0} />
            </linearGradient>
          </defs>
          <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
          <XAxis
            dataKey="t"
            tick={{ fill: "#64748b", fontSize: 10 }}
            tickLine={false}
            axisLine={false}
          />
          <YAxis
            domain={[0, 100]}
            tick={{ fill: "#64748b", fontSize: 10 }}
            tickLine={false}
            axisLine={false}
            tickFormatter={(v) => `${v}%`}
          />
          <Tooltip
            contentStyle={{
              background: "#1e293b",
              border: "1px solid #334155",
              borderRadius: "6px",
              color: "#f1f5f9",
              fontSize: "12px",
            }}
            formatter={(v) => [`${v}%`, "CPU"]}
            labelFormatter={(l) => `t=${l}s`}
          />
          <Area
            type="monotone"
            dataKey="cpu"
            stroke="#3b82f6"
            strokeWidth={2}
            fill="url(#cpuGrad)"
            isAnimationActive={false}
          />
        </AreaChart>
      </ResponsiveContainer>
    </div>
  );
}

function AnomalyFeed({ anomalies }) {
  if (!anomalies?.length) {
    return (
      <div className="rounded-xl border border-slate-700 bg-gray-900 p-5 h-full">
        <p className="text-slate-400 text-xs uppercase tracking-widest mb-3">
          Anomaly Feed
        </p>
        <p className="text-slate-600 text-sm text-center mt-8">
          No anomalies detected yet…
        </p>
      </div>
    );
  }

  return (
    <div className="rounded-xl border border-slate-700 bg-gray-900 p-5 h-full">
      <p className="text-slate-400 text-xs uppercase tracking-widest mb-3">
        Anomaly Feed — live
      </p>
      <div className="space-y-2 overflow-y-auto max-h-[240px] pr-1">
        {anomalies.map((a, i) => (
          <div
            key={i}
            className={`rounded-lg px-3 py-2 border text-xs ${
              a.label === "Critical"
                ? "border-red-800 bg-red-900/20"
                : "border-slate-700 bg-slate-800/30"
            }`}
          >
            <div className="flex justify-between items-center mb-0.5">
              <span
                className={`font-bold uppercase tracking-widest ${
                  a.label === "Critical" ? "text-red-400" : "text-green-400"
                }`}
              >
                {a.label === "Critical" ? "🔴" : "🟢"} {a.label}
              </span>
              <span className="text-slate-500">{fmtTime(a.received_at)}</span>
            </div>
            <p className="text-slate-300 truncate">{a.log}</p>
            <div className="flex gap-3 mt-1 text-slate-500">
              <span>conf: {a.confidence_pct}%</span>
              {a.triggered_remediation && (
                <span className="text-orange-400 font-semibold">
                  ⚡ remediation triggered
                </span>
              )}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

function RemediationHistory({ remediations }) {
  if (!remediations?.length) return null;

  return (
    <div className="rounded-xl border border-slate-700 bg-gray-900 p-5">
      <p className="text-slate-400 text-xs uppercase tracking-widest mb-3">
        Remediation History
      </p>
      <div className="space-y-2 overflow-y-auto max-h-[180px] pr-1">
        {remediations.map((r, i) => (
          <div
            key={i}
            className="rounded-lg px-3 py-2 border border-orange-900/50 bg-orange-900/10 text-xs"
          >
            <div className="flex justify-between items-center mb-1">
              <span className="text-orange-400 font-bold">
                {r.target_deployment}
              </span>
              <span
                className={`font-semibold ${
                  r.within_sla ? "text-green-400" : "text-red-400"
                }`}
              >
                {fmtMs(r.total_latency_ms)}{" "}
                {r.within_sla ? "✅ SLA OK" : "⚠️ SLA MISS"}
              </span>
            </div>
            <p className="text-slate-400 truncate">{r.trigger_log_snippet}</p>
            <p className="text-slate-500 mt-0.5">
              {fmtTime(r.triggered_at)} → {fmtTime(r.completed_at)} &nbsp;|&nbsp;
              confidence: {r.rca_confidence_pct}%
            </p>
          </div>
        ))}
      </div>
    </div>
  );
}

// ─── Main Page ────────────────────────────────────────────────────────────────
export default function Dashboard() {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [cpuHistory, setCpuHistory] = useState(() =>
    Array.from({ length: CPU_HISTORY_POINTS }, (_, i) => ({
      t: -(CPU_HISTORY_POINTS - i),
      cpu: 0,
    }))
  );
  const tickRef = useRef(0);

  useEffect(() => {
    let cancelled = false;

    async function poll() {
      try {
        const res = await fetch(`${API_BASE}/status`);
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const json = await res.json();

        if (!cancelled) {
          setData(json);
          setError(null);

          const cpuNow = json.metrics?.cpu_usage_percent ?? 0;
          tickRef.current += 1;
          const tick = tickRef.current;

          setCpuHistory((prev) => {
            const next = [...prev.slice(1), { t: tick, cpu: cpuNow }];
            return next;
          });
        }
      } catch (err) {
        if (!cancelled) setError(err.message);
      }
    }

    poll();
    const id = setInterval(poll, POLL_INTERVAL_MS);
    return () => {
      cancelled = true;
      clearInterval(id);
    };
  }, []);

  const hasActiveRemediation =
    data?.remediations?.[0] &&
    Date.now() - new Date(data.remediations[0].completed_at).getTime() < 30_000;

  return (
    <div className="min-h-screen p-6" style={{ background: "#0a0e1a" }}>
      {/* ── Header ── */}
      <div className="flex items-center justify-between mb-6">
        <div>
          <h1 className="text-2xl font-bold text-white tracking-tight">
            AIOps Observability
          </h1>
          <p className="text-slate-500 text-sm">
            Real-time ML root-cause analysis &amp; automated remediation
          </p>
        </div>
        <div className="text-right text-xs text-slate-600">
          <p>Polling every 1s</p>
          <p>{data?.last_updated ? fmtTime(data.last_updated) : "—"}</p>
          {error && <p className="text-red-400 mt-1">⚠️ {error}</p>}
        </div>
      </div>

      {/* ── Status Banner ── */}
      <StatusBanner
        status={data?.status}
        metrics={data?.metrics}
        counters={data?.counters}
      />

      {/* ── Remediation Alert (prominent when active) ── */}
      {hasActiveRemediation && (
        <RemediationAlert remediations={data?.remediations} />
      )}

      {/* ── Main 2-column grid ── */}
      <div className="grid grid-cols-2 gap-5 mb-5">
        <CpuChart data={cpuHistory} />
        <AnomalyFeed anomalies={data?.anomalies} />
      </div>

      {/* ── Remediation history ── */}
      {data?.remediations?.length > 0 && (
        <RemediationHistory remediations={data?.remediations} />
      )}

      {/* ── Model info footer ── */}
      <div className="mt-5 flex gap-4 text-xs text-slate-700">
        <span>Model: TF-IDF + LogisticRegression (CPU-only)</span>
        <span>|</span>
        <span>
          Model ready:{" "}
          <span className={data?.model_ready ? "text-green-600" : "text-red-600"}>
            {data?.model_ready ? "yes" : "no"}
          </span>
        </span>
        <span>|</span>
        <span>Remediation target: deployment/payment</span>
        <span>|</span>
        <span>SLA target: &lt; 15,000 ms end-to-end</span>
      </div>
    </div>
  );
}
