/** Analytix Visualization Engine v2: pure, testable, source-independent planning. */
import type { ChatChartData } from './api';

export type ChartKind = 'bar'|'line'|'area'|'heatmap'|'pie'|'donut'|'point-map'|'sankey'|'scatter'|'stacked-bar'|'treemap'|'funnel'|'radar';
export type ChartConfig = {
  type: ChartKind; xIndex: number; yIndexes: number[]; xKey?: string; yKeys?: string[]; sort: 'none'|'asc'|'desc';
  title: string; description: string; color: string; palette?: string;
  seriesColors?: Record<string,string>; specificationVersion?: number;
  userSelectedMetrics?: boolean; showLabels: boolean; showTooltip: boolean; smooth: boolean;
};
export const PALETTES: Record<string,string[]> = {
  Accessible: ['#0072B2','#E69F00','#009E73','#CC79A7','#D55E00','#56B4E9'],
  Enterprise: ['#2563EB','#F59E0B','#10B981','#8B5CF6','#EC4899','#06B6D4'],
  Ocean: ['#0077B6','#00B4D8','#90E0EF','#023E8A','#48CAE4','#0096C7'],
  Vibrant: ['#7C3AED','#F43F5E','#F59E0B','#14B8A6','#3B82F6','#84CC16'],
  Nature: ['#166534','#65A30D','#0D9488','#84CC16','#92400E','#38BDF8'],
  Executive: ['#334155','#0F766E','#D97706','#64748B','#9333EA','#DC2626'],
};
export const CHART_TYPES: ChartKind[] = ['bar','stacked-bar','line','area','pie','donut','scatter','heatmap','treemap','funnel','radar','point-map','sankey'];
export const numberValue = (v: unknown):number => typeof v === 'number' ? v : Number(String(v??'').replace(/[$,%\s,]/g,''));
export const isNumeric = (rows: unknown[][], i:number):boolean => {
  const values=rows.map(r=>r[i]).filter(v=>v!==null&&v!==undefined&&String(v).trim()!=='');
  return values.length>0&&values.every(v=>Number.isFinite(numberValue(v)));
};
export const cleanName=(s:string)=>s.replace(/_/g,' ').replace(/\blob\b/gi,'LOB');
export function preferredMetrics(columns:string[],nums:number[]):number[]{
 const norm=(s:string)=>s.toLowerCase().replace(/[\s-]+/g,'_');
 const entries=nums.map(i=>({i,n:norm(columns[i])}));
 for(const a of entries.filter(e=>e.n.startsWith('actual_'))){
   const suffix=a.n.slice(7); const b=entries.find(e=>e.n===`expected_${suffix}`);
   if(b) return [a.i,b.i];
 }
 const derived=nums.filter(i=>/(frequency|rate|ratio|percentage|percent|margin|growth)/i.test(columns[i]));
 return (derived.length?derived:nums).slice(0,2);
}
export function disparateScale(columns:string[],ys:number[],rows:unknown[][]):boolean{
 if(ys.length!==2 || !ys.every(i=>/(frequency|rate|ratio|percentage|percent)/i.test(columns[i])))return false;
 const vals=ys.map(i=>Math.max(0,...rows.map(r=>Math.abs(numberValue(r[i]))).filter(Number.isFinite)));
 return Math.min(...vals)>0 && Math.max(...vals)/Math.min(...vals)>=20;
}
export function seriesColor(c:ChartConfig,name:string,i:number):string{
 return c.seriesColors?.[name] || (PALETTES[c.palette||'Accessible']||PALETTES.Accessible)[i%6];
}
/** Keep explicit edits untouched; only repair known legacy auto-generated configurations. */
export function restoreChart(data:ChatChartData,saved:Partial<ChartConfig>|null):ChartConfig{
 const nums=data.columns.map((_,i)=>i).filter(i=>isNumeric(data.rows,i));
 const suggested=preferredMetrics(data.columns,nums);
 const mapped = Array.isArray(saved?.yKeys) ? saved.yKeys.map(key=>data.columns.indexOf(key)).filter(i=>nums.includes(i)) : [];
 const savedYs=mapped.length?mapped:(Array.isArray(saved?.yIndexes)?saved.yIndexes.filter(i=>nums.includes(i)):[]);
 const comparable=suggested.length===2&&/actual/i.test(data.columns[suggested[0]])&&/expected/i.test(data.columns[suggested[1]]);
 const legacyWrong=comparable&&savedYs.length>0&&!saved?.userSelectedMetrics&&
   (savedYs.length!==suggested.length||savedYs.some((v,i)=>v!==suggested[i]));
 const ys=!savedYs.length||legacyWrong?suggested:savedYs;
 const cats=data.columns.map((_,i)=>i).filter(i=>!nums.includes(i));
 const title=`${ys.map(i=>cleanName(data.columns[i])).join(' vs ')||'Result'} by ${cleanName(data.columns[cats[0]??0]||'category')}`;
 const result:ChartConfig={type:disparateScale(data.columns,ys,data.rows)?'line':'bar',xIndex:cats[0]??0,yIndexes:ys,sort:'none',title,
   description:'',color:'#0072B2',palette:'Accessible',seriesColors:{},showLabels:false,showTooltip:true,smooth:false,
   ...saved,specificationVersion:3};
 result.yIndexes=ys;
 result.xIndex=saved?.xKey&&data.columns.includes(saved.xKey)?data.columns.indexOf(saved.xKey):(saved?.xIndex??cats[0]??0);
 result.xKey=data.columns[result.xIndex];
 result.yKeys=ys.map(i=>data.columns[i]);
 if(legacyWrong){result.title=title;result.type=disparateScale(data.columns,ys,data.rows)?'line':'bar';}
 return result;
}
export function validateChart(data:ChatChartData,c:ChartConfig):string|null{
 if(!data.columns.length||!data.rows.length)return 'No query result rows are available.';
 if(data.rows.length>5000)return 'Result contains more than 5,000 rows. Use a governed aggregate or filtered query before rendering; data is not silently truncated.';
 if(!Number.isInteger(c.xIndex)||c.xIndex<0||c.xIndex>=data.columns.length)return 'Invalid dimension column.';
 if(!c.yIndexes.length||c.yIndexes.some(i=>!isNumeric(data.rows,i)))return 'Select at least one valid numeric metric.';

 if(['scatter','point-map'].includes(c.type)&&c.yIndexes.length<2)return 'Scatter charts require two numeric metrics.';
 return null;
}
