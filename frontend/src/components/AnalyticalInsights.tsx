import { useMemo } from "react";
import type { ChatChartData } from "../lib/api";

type EvidenceInsight = { statement: string; evidence: string; status: "Calculated" | "Hypothesis" };

function numberFromCell(value: unknown): number | null {
  if (typeof value === "number") return Number.isFinite(value) ? value : null;
  if (typeof value !== "string" || !value.trim()) return null;
  const cleaned = value.trim().replace(/,/g, "");
  if (!/^-?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?$/i.test(cleaned)) return null;
  const numeric = Number(cleaned);
  return Number.isFinite(numeric) ? numeric : null;
}
function fmt(value: number): string {
  if (value === 0) return "0";
  const absolute = Math.abs(value);
  return value.toLocaleString("en-US", { maximumFractionDigits: absolute < 0.0001 ? 9 : absolute < 0.01 ? 7 : absolute < 1 ? 5 : 2 });
}
/** Interprets ONLY returned, authorized aggregates. Does not infer causality. */
export function deriveAnalyticalInsights(data: ChatChartData): EvidenceInsight[] {
  if (!data.columns?.length || !data.rows?.length) return [];
  const cols = data.columns.map(c => String(c).toLowerCase().replace(/[\s-]+/g, "_"));
  const actualIndex = cols.findIndex(c => /(?:^|_)actual(?:_|$)/.test(c) && /(frequency|rate|ratio|percent|pct)/.test(c));
  const expectedIndex = cols.findIndex(c => /(?:^|_)(expected|predicted|forecast|budgeted)(?:_|$)/.test(c) && /(frequency|rate|ratio|percent|pct)/.test(c));
  if (actualIndex < 0 || expectedIndex < 0 || actualIndex === expectedIndex) return [];
  const pairs = data.rows.slice(0, 10000).map(row => ({ actual: numberFromCell(row[actualIndex]), expected: numberFromCell(row[expectedIndex]) }))
    .filter((p): p is { actual: number; expected: number } => p.actual !== null && p.expected !== null);
  if (pairs.length < 2) return [];
  const validCount = pairs.length;
  const countBelow = pairs.filter(p => p.actual < p.expected).length;
  const countAbove = pairs.filter(p => p.actual > p.expected).length;
  const insights: EvidenceInsight[] = [];
  if (countBelow === validCount || countAbove === validCount) {
    const direction = countBelow === validCount ? "below" : "above";
    insights.push({ status: "Calculated", statement: `Actual values are ${direction} expected values in all ${validCount} comparable groups.`, evidence: `Computed from ${validCount} pairs of ${data.columns[actualIndex]} and ${data.columns[expectedIndex]}.` });
  } else {
    insights.push({ status: "Calculated", statement: `${countBelow} groups are below expectation, ${countAbove} are above, and ${validCount-countBelow-countAbove} are equal.`, evidence: `Computed from ${validCount} comparable result rows.` });
  }
  const ratios = pairs.filter(p => p.actual > 0 && p.expected > 0).map(p => p.expected / p.actual);
  if (ratios.length === pairs.length && ratios.length > 0) {
    const average = ratios.reduce((a, b) => a + b, 0) / ratios.length;
    const min = Math.min(...ratios), max = Math.max(...ratios);
    if (average >= 10 && min > 0 && max / min <= 1.2) {
      insights.push({ status: "Calculated", statement: `Expected values are roughly ${fmt(average)}× actual values; the scale gap is consistent across groups.`, evidence: `Expected ÷ actual ranges from ${fmt(min)}× to ${fmt(max)}×. These are ratios of the returned metrics, not root-cause findings.` });
      insights.push({ status: "Hypothesis", statement: "A shared units, denominator, reporting-period, or population-definition mismatch may explain the consistent gap.", evidence: "Verify metric definitions and source coverage with the data owner before interpreting performance or claiming a root cause." });
    }
  }
  // Flag significant variation in a pairwise difference without falsely claiming causality.
  const differences = pairs.map(p => p.expected - p.actual);
  const sameDirection = countBelow === validCount || countAbove === validCount;
  if (sameDirection && differences.length >= 3) {
    const averageGap = differences.reduce((a, b) => a + b, 0) / differences.length;
    const minGap = Math.min(...differences), maxGap = Math.max(...differences);
    if (Math.abs(averageGap) > 1e-12) {
      const spread = (maxGap - minGap) / Math.abs(averageGap);
      if (spread <= 0.1) {
        insights.push({ status: "Calculated", statement: `The absolute actual-to-expected gap is also similar across groups (range: ${fmt(minGap)} to ${fmt(maxGap)}).`, evidence: "Computed from the returned aggregate values; similarity alone does not identify its cause." });
      }
    }
  }
  return insights;
}

export default function AnalyticalInsights({ data }: { data: ChatChartData }) {
  const insights = useMemo(() => deriveAnalyticalInsights(data), [data]);
  if (!insights.length) return null;
  return (
    <section style={{ border: "1px solid var(--line)", borderRadius: 10, padding: 14, marginBottom: 12, background: "var(--surface)" }}>
      <div style={{ fontSize: 12, fontWeight: 700, marginBottom: 8 }}>Evidence-based analytical interpretation</div>
      <div style={{ fontSize: 12, color: "var(--ink-soft)", marginBottom: 10 }}>Calculated from displayed query-result rows only (up to 10,000 rows); no additional model or external service is called. Comparisons are not proof of causality.</div>
      {insights.map((insight, index) => (
        <div key={index} style={{ marginBottom: 12, lineHeight: 1.5 }}>
          <div><strong>{insight.status === "Calculated" ? "Verified calculation" : "Investigation hypothesis"}:</strong> {insight.statement}</div>
          <div style={{ color: "var(--ink-soft)", fontSize: 12 }}>{insight.evidence}</div>
        </div>
      ))}
    </section>
  );
}
