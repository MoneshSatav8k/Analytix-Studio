import { useMemo } from "react";
import { isNumeric } from "../lib/visualizationEngine";
import AnalyticsDataTable from "./AnalyticsDataTable";
import ChatDataChart from "./ChatDataChart";
import type { ChartConfig } from "./ChatDataChart";
import AnalyticalInsights from "./AnalyticalInsights";
import ExecutionStepper from "./ExecutionStepper";
import MarkdownLite from "./MarkdownLite";
import SqlWorkbench from "./SqlWorkbench";
import { ChatChartData } from "../lib/api";

function formatMetricValue(value: number): string {
  if (value === 0) return "0";
  const abs = Math.abs(value);
  // Never round small but non-zero business metrics (frequencies, ratios) to zero.
  const decimals = abs < 0.0001 ? 8 : abs < 0.01 ? 6 : abs < 1 ? 4 : 2;
  return new Intl.NumberFormat("en", { maximumFractionDigits: decimals }).format(value);
}

interface Props {
  token: string;
  summary: string | null;
  data: ChatChartData | null;
  sql: string | null;
  processingStatus?: string[] | null;
  traceability?: Record<string, any> | null;
  loading?: boolean;
  activeStage?: number;
  onDataChange?: (data: ChatChartData, sql: string) => void;
  hideSummary?: boolean;
  onPinChart?: (config: ChartConfig) => void;
  chartPinned?: boolean;
  initialChartConfig?: Partial<ChartConfig> | null;
}

export default function AnalyticalResponse({ token, summary, data, sql, processingStatus, traceability, loading = false, activeStage, onDataChange, hideSummary = false, onPinChart, chartPinned = false, initialChartConfig = null }: Props) {
  const hasNumeric = Boolean(data?.rows?.length && data.columns.some((_, index) => isNumeric(data.rows, index)));
  const takeaways = useMemo(() => {
    if (!data?.columns?.length || !data.rows?.length) return [];
    const out: string[] = [];
    data.columns.forEach((column, ci) => {
      const nums = data.rows.map(r => Number(String(r[ci] ?? "").replace(/[$,%\s,]/g, ""))).filter(Number.isFinite);
      if (nums.length < 2) return;
      const min = Math.min(...nums), max = Math.max(...nums);
      if (min !== max) out.push(`${column}: ${formatMetricValue(min)} to ${formatMetricValue(max)}.`);
    });
    return out.slice(0, 4);
  }, [data]);

  if (!summary && !data && !sql && !loading) return null;

  return (
    <div style={styles.wrap}>
      {loading && <ExecutionStepper loading activeIndex={activeStage} compact />}
      {!loading && processingStatus && <ExecutionStepper loading={false} completed processingStatus={processingStatus} compact collapsible />}

      {((summary && !hideSummary) || takeaways.length > 0) && (
        <section style={styles.section}>
          {summary && !hideSummary && (
            <>
              <div style={styles.sectionTitle}>Executive summary</div>
              <div style={styles.summary}><MarkdownLite text={summary} /></div>
            </>
          )}
          {takeaways.length > 0 && (
            <div style={summary && !hideSummary ? styles.takeaways : styles.takeawaysOnly}>
              <div style={styles.subTitle}>Key takeaways</div>
              <ul>{takeaways.map((t, i) => <li key={i}>{t}</li>)}</ul>
            </div>
          )}
        </section>
      )}

      {hasNumeric && data && data.columns.length > 0 && <AnalyticalInsights data={data} />}

      {data && data.columns.length > 0 && (
        <>
          {hasNumeric && <ChatDataChart data={data} onPin={onPinChart} pinned={chartPinned} initialConfig={initialChartConfig} />}
          <AnalyticsDataTable data={data} title={`Result table`} />
        </>
      )}

      {(sql || traceability?.query || traceability?.plan) && (
        <details style={styles.details}>
          <summary style={styles.detailsSummary}>Technical details</summary>
          <div style={styles.detailsBody}>
            <SqlWorkbench token={token} sql={sql} onResult={(next, nextSql) => onDataChange?.(next, nextSql)} />
            {traceability?.query && <div><strong>Semantic query plan:</strong><pre style={styles.pre}>{String(traceability.query)}</pre></div>}
            {traceability?.plan && <div><strong>Plan:</strong><pre style={styles.pre}>{typeof traceability.plan === "string" ? traceability.plan : JSON.stringify(traceability.plan, null, 2)}</pre></div>}
            {processingStatus?.length ? <div><strong>Agent stages:</strong> {processingStatus.join(" → ")}</div> : null}
          </div>
        </details>
      )}
    </div>
  );
}

const styles: Record<string, React.CSSProperties> = {
  wrap: { marginTop: 12 },
  section: { border: "1px solid var(--line)", borderRadius: 10, background: "var(--surface)", padding: 14, marginBottom: 12 },
  sectionTitle: { fontSize: 11, fontFamily: "var(--mono)", textTransform: "uppercase", letterSpacing: .5, color: "var(--ink-soft)", marginBottom: 8, fontWeight: 700 },
  summary: { fontSize: 14, lineHeight: 1.6 },
  takeaways: { marginTop: 12, paddingTop: 10, borderTop: "1px solid var(--line)", fontSize: 12.5, lineHeight: 1.5 },
  takeawaysOnly: { fontSize: 12.5, lineHeight: 1.5 },
  subTitle: { fontWeight: 700, marginBottom: 4 },
  details: { border: "1px solid var(--line)", borderRadius: 10, background: "var(--paper)", padding: "10px 12px", fontSize: 12 },
  detailsSummary: { cursor: "pointer", fontWeight: 700, color: "var(--ink)", listStyle: "none" },
  detailsBody: { marginTop: 10, display: "grid", gap: 10, color: "var(--ink-soft)" },
  pre: { whiteSpace: "pre-wrap", overflowWrap: "anywhere", background: "var(--surface)", border: "1px solid var(--line)", borderRadius: 7, padding: 8, fontFamily: "var(--mono)", fontSize: 11, color: "var(--ink)", margin: "6px 0 0" },
};
