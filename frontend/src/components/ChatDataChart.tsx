import { useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import * as echarts from "echarts/core";
import { BarChart, LineChart, PieChart, ScatterChart, HeatmapChart, SankeyChart, TreemapChart, FunnelChart, RadarChart } from "echarts/charts";
import { GridComponent, TooltipComponent, LegendComponent, TitleComponent, ToolboxComponent, DataZoomComponent, VisualMapComponent, RadarComponent } from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";
echarts.use([BarChart,LineChart,PieChart,ScatterChart,HeatmapChart,SankeyChart,TreemapChart,FunnelChart,RadarChart,GridComponent,TooltipComponent,LegendComponent,TitleComponent,ToolboxComponent,DataZoomComponent,VisualMapComponent,RadarComponent,CanvasRenderer]);
import { ChatChartData } from "../lib/api";

import { type ChartKind, type ChartConfig, CHART_TYPES, PALETTES, cleanName, isNumeric, restoreChart, validateChart, seriesColor } from "../lib/visualizationEngine";
import { buildChartOption } from "../lib/echartsOptions";
export type { ChartConfig } from "../lib/visualizationEngine";

interface Props {
  data: ChatChartData;
  onPin?: (config: ChartConfig) => void;
  onSave?: (config: ChartConfig) => Promise<void>;
  initialConfig?: Partial<ChartConfig> | null;
  pinned?: boolean;
  dashboardMode?: boolean;
}

export default function ChatDataChart({ data, onPin, onSave, pinned = false, initialConfig = null, dashboardMode = false }: Props) {
  const chartRef = useRef<HTMLDivElement | null>(null);
  const instanceRef = useRef<echarts.ECharts | null>(null);
  const [editOpen, setEditOpen] = useState(false);
  const [fullscreen, setFullscreen] = useState(false);
  const [saveStatus, setSaveStatus] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [portalReady, setPortalReady] = useState(false);
  const [drawerTop, setDrawerTop] = useState(104);
  useEffect(() => { setPortalReady(true); }, []);
  useEffect(() => {
    if (!editOpen) return;
    // Respect the application's sticky header AND the tab/navigation bar.
    const header = document.querySelector('header');
    const nav = document.querySelector('.rz-navbar');
    const updateTop = () => {
      const bottom = nav?.getBoundingClientRect().bottom ?? header?.getBoundingClientRect().bottom ?? 104;
      setDrawerTop(Math.max(0, Math.min(window.innerHeight - 80, Math.round(bottom))));
    };
    updateTop();
    const observer = new ResizeObserver(updateTop);
    if (header) observer.observe(header);
    if (nav) observer.observe(nav);
    window.addEventListener('resize', updateTop);
    window.addEventListener('scroll', updateTop, true);
    return () => { observer.disconnect(); window.removeEventListener('resize', updateTop); window.removeEventListener('scroll', updateTop, true); };
  }, [editOpen]);
  const [config, setConfig] = useState<ChartConfig>(() => restoreChart(data, initialConfig));

  const numericIndexes = useMemo(() => data.columns.map((_, i) => i).filter(i => isNumeric(data.rows, i)), [data]);
  const categoryIndexes = useMemo(() => data.columns.map((_, i) => i).filter(i => !numericIndexes.includes(i)), [data, numericIndexes]);

  // Parent pages create inline data/config objects. Do not reset edited selections on every render.
  const dataSignature = JSON.stringify([data.columns, data.rows]);
  const savedSignature = JSON.stringify(initialConfig);
  useEffect(() => { setConfig(restoreChart(data, initialConfig)); }, [dataSignature, savedSignature]);

  const preparedRows = useMemo(() => {
    const rows = data.rows.map(row => ({ row, x: String(row[config.xIndex] ?? "—") }));
    if (config.sort === "none" || config.yIndexes[0] === undefined) return rows;
    const idx = config.yIndexes[0];
    return rows.sort((a, b) => (Number(a.row[idx]) - Number(b.row[idx])) * (config.sort === "asc" ? 1 : -1));
  }, [data, config.xIndex, config.sort, config.yIndexes]);

  useEffect(() => {
    if (!chartRef.current || !data.rows.length) return;
    let chart = instanceRef.current;
    if (chart && (chart.isDisposed() || chart.getDom() !== chartRef.current)) {
      if (!chart.isDisposed()) chart.dispose();
      chart = null;
    }
    if (!chart) chart = echarts.init(chartRef.current);
    instanceRef.current = chart;
    const issue = validateChart(data, config);
    if (issue) { chart.clear(); return; }
    const option = buildChartOption(data, config);
    chart.setOption(option, true);
    const resize = () => { if (!chart.isDisposed() && chartRef.current?.clientWidth && chartRef.current?.clientHeight) chart.resize(); };
    const observer = new ResizeObserver(resize);
    observer.observe(chartRef.current);
    window.addEventListener("resize", resize);
    const frame = requestAnimationFrame(resize);
    return () => { cancelAnimationFrame(frame); observer.disconnect(); window.removeEventListener("resize", resize); };
  }, [dataSignature, preparedRows, config, numericIndexes, categoryIndexes]);

  useEffect(() => () => { instanceRef.current?.dispose(); instanceRef.current = null; }, []);
  useEffect(() => {
    // A side editor changes the chart width without resizing the browser window.
    const frame = requestAnimationFrame(() => instanceRef.current?.resize());
    return () => cancelAnimationFrame(frame);
  }, [editOpen, fullscreen]);

  function update(patch: Partial<ChartConfig>) { setSaveStatus(null); setConfig(c => {
    const next={...c,...patch};
    return {...next,xKey:data.columns[next.xIndex],yKeys:next.yIndexes.map(i=>data.columns[i])};
  }); }
  function snapshot() { return {...config,xKey:data.columns[config.xIndex],yKeys:config.yIndexes.map(i=>data.columns[i]),specificationVersion:3}; }
  async function save() {
    if (!onSave || saving) return;
    setSaving(true); setSaveStatus(null);
    try { await onSave(snapshot()); setSaveStatus("Changes saved"); }
    catch { setSaveStatus("Save failed — changes are not persisted"); }
    finally { setSaving(false); }
  }
  function reset() { setConfig(restoreChart(data, null)); }
  function download() { const url = instanceRef.current?.getDataURL({ type: "png", pixelRatio: 2, backgroundColor: "#ffffff" }); if (!url) return; const a = document.createElement("a"); a.href = url; a.download = `analytix-chart-${Date.now()}.png`; a.click(); }

  const configIssue = validateChart(data, config);
  const limitedSeries = ["pie","donut","treemap","funnel","heatmap"].includes(config.type) && config.yIndexes.length>1;
  const chart = (
    <div style={{ ...styles.chartShell, height: fullscreen ? "calc(100vh - 130px)" : dashboardMode ? "100%" : 430, minHeight: 360 }}>
      <div style={styles.chartToolbar}>
        <span style={styles.autoBadge}>Apache ECharts</span>
        <div style={styles.chartActions}>
          <button onClick={() => setEditOpen(v => !v)} style={styles.toolBtn} title="Edit visualization">⚙ Edit visualization</button>
          {onPin && <button onClick={() => onPin(snapshot())} style={styles.pinBtn} title="Pin visualization to dashboard">{pinned ? "📌 Pinned" : "📌 Pin to Dashboard"}</button>}
          <button onClick={download} style={styles.toolBtn}>↓ Export</button>
          <button onClick={() => setFullscreen(true)} style={styles.toolBtn}>⛶ Fullscreen</button>
        </div>
      </div>
      {configIssue && <div role="alert" style={{padding:12,color:"#b45309"}}>{configIssue}</div>}
      {limitedSeries && <div role="status" style={{padding:"3px 12px",fontSize:11,color:"#92400e"}}>This chart type displays only the first selected metric. Use Bar or Line to compare all selected metrics.</div>}
      <div ref={chartRef} style={{ width: "100%", height: 350, flex: "1 1 auto", minHeight: 280 }} />
    </div>
  );

  return (
    <div className="analytix-chart-responsive" style={{ ...styles.wrap, height: dashboardMode ? "100%" : undefined, display: "flex", flexDirection: "column" }}>
      <style>{`.analytix-chart-responsive aside label {display:flex;flex-direction:column;gap:5px;font-size:12px;font-weight:600;color:var(--ink);min-width:0} .analytix-chart-responsive aside label:has(input[type=checkbox]){flex-direction:row;align-items:center} .analytix-chart-responsive aside select,.analytix-chart-responsive aside input:not([type=checkbox]):not([type=color]) {display:block;width:100%;min-width:0;box-sizing:border-box;padding:9px;border-radius:7px;border:1px solid var(--line);background:var(--paper);color:var(--ink);font-size:12px} .analytix-chart-responsive aside select[multiple]{min-height:108px} .analytix-chart-responsive aside input[type=color]{width:100%;height:34px} .analytix-chart-responsive .analytix-chart-title{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}`}</style>
      {fullscreen ? (
        <div style={styles.fullscreen}><div style={styles.fullHeader}><strong>{config.title || "Visualization"}</strong><button onClick={() => setFullscreen(false)} style={styles.toolBtn}>Close</button></div>{chart}</div>
      ) : chart}
      {editOpen && portalReady && createPortal(
        <div className="analytix-chart-responsive" style={{...styles.portalRoot, top: drawerTop}}>
        <aside aria-label="Edit visualization" style={styles.drawer}>
          <div style={styles.drawerHeader}><strong>Edit visualization</strong><button onClick={() => setEditOpen(false)} style={styles.close}>×</button></div>
          <label>Chart type<select value={config.type} onChange={e => update({ type: e.target.value as ChartKind })}>{CHART_TYPES.map(t => <option key={t} value={t}>{t === "point-map" ? "Point map" : t[0].toUpperCase() + t.slice(1)}</option>)}</select></label>
          <label>X-axis<select value={config.xIndex} onChange={e => update({ xIndex: Number(e.target.value) })}>{data.columns.map((c, i) => <option key={i} value={i}>{c}</option>)}</select></label>
          <small>Use Ctrl / Cmd to select multiple metrics.</small><label>Y-axis / metric<select multiple value={config.yIndexes.map(String)} onChange={e => update({ yIndexes: Array.from(e.target.selectedOptions).map(o => Number(o.value)), userSelectedMetrics: true })}>{numericIndexes.map(i => <option key={i} value={i}>{data.columns[i]}</option>)}</select></label>
          <label>Sort<select value={config.sort} onChange={e => update({ sort: e.target.value as ChartConfig["sort"] })}><option value="none">Original</option><option value="asc">Ascending</option><option value="desc">Descending</option></select></label>
          <label>Chart title<input value={config.title} onChange={e => update({ title: e.target.value })} /></label>
          <label>Description<input value={config.description} onChange={e => update({ description: e.target.value })} /></label>
          <label>Color palette<select value={config.palette || "Accessible"} onChange={e => update({ palette: e.target.value, seriesColors: {} })}>{Object.keys(PALETTES).map(name => <option key={name} value={name}>{name}</option>)}</select></label>
          <div style={{ display: "flex", gap: 4 }} aria-label="Palette preview">{(PALETTES[config.palette || "Accessible"] || PALETTES.Accessible).map((color, i) => <span key={i} style={{ flex: 1, height: 18, background: color, borderRadius: 3 }} />)}</div>
          <strong style={{ fontSize: 12 }}>Individual metric colors</strong>
          {config.yIndexes.map((index, ordinal) => <label key={index}>{cleanName(data.columns[index])}<input type="color" value={seriesColor(config, data.columns[index], ordinal)} onChange={e => update({ seriesColors: { ...config.seriesColors, [data.columns[index]]: e.target.value } })} /></label>)}
          <label><input type="checkbox" checked={config.showLabels} onChange={e => update({ showLabels: e.target.checked })} /> Labels</label>
          <label><input type="checkbox" checked={config.showTooltip} onChange={e => update({ showTooltip: e.target.checked })} /> Tooltips</label>
          <label><input type="checkbox" checked={config.smooth} onChange={e => update({ smooth: e.target.checked })} /> Smooth lines</label>
          {onSave && <button onClick={save} disabled={saving} style={styles.pinBtn}>{saving ? "Saving…" : "Save chart changes"}</button>}
          {saveStatus && <small role="status">{saveStatus}</small>}
          <button onClick={reset} style={styles.reset}>Reset to defaults</button>
        </aside>
        </div>, document.body
      )}
    </div>
  );
}

const styles: Record<string, React.CSSProperties> = {
  wrap: { position: "relative", marginTop: 0, minWidth: 0 },
  chartShell: { border: "1px solid var(--line)", borderRadius: 10, background: "var(--surface)", overflow: "hidden", display: "flex", flexDirection: "column", minWidth: 0 },
  chartToolbar: { display: "flex", justifyContent: "space-between", alignItems: "center", padding: "8px 10px", borderBottom: "1px solid var(--line)" },
  autoBadge: { fontSize: 10, fontFamily: "var(--mono)", color: "var(--ink-soft)" },
  chartActions: { display: "flex", gap: 5, flexWrap: "wrap" },
  toolBtn: { border: "1px solid var(--line)", background: "var(--surface)", color: "var(--ink)", borderRadius: 7, padding: "6px 9px", fontSize: 11, cursor: "pointer" },
  pinBtn: { border: "1px solid var(--primary)", background: "var(--primary-soft)", color: "var(--primary)", borderRadius: 7, padding: "6px 9px", fontSize: 11, fontWeight: 700, cursor: "pointer" },
  portalRoot: { position: "fixed", top: 0, right: 0, bottom: 0, width: "min(380px, 100vw)", zIndex: 5000, pointerEvents: "none" },
  drawer: { position: "absolute", inset: 0, boxSizing: "border-box", width: "100%", maxWidth: "100%", minHeight: 0, overflowY: "auto", background: "var(--surface)", borderLeft: "1px solid var(--line)", boxShadow: "-12px 0 32px rgba(0,0,0,.16)", padding: 20, display: "flex", flexDirection: "column", gap: 14, fontSize: 12, pointerEvents: "auto" },
  drawerHeader: { display: "flex", justifyContent: "space-between", alignItems: "center", paddingBottom: 8, borderBottom: "1px solid var(--line)" },
  close: { border: 0, background: "transparent", fontSize: 20, cursor: "pointer", color: "var(--ink-soft)" },
  fullscreen: { position: "fixed", inset: 18, zIndex: 3000, background: "var(--surface)", border: "1px solid var(--line)", borderRadius: 12, boxShadow: "0 20px 70px rgba(0,0,0,.3)", padding: 10, overflow: "auto" },
  fullHeader: { display: "flex", justifyContent: "space-between", alignItems: "center", padding: 8 },
  reset: { border: "1px solid var(--line)", background: "var(--paper)", color: "var(--ink)", borderRadius: 7, padding: 8, cursor: "pointer", fontWeight: 700 },
};
