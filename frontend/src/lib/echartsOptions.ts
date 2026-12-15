/** Stateless ECharts adapter. No network calls, no database access, no mutable chart state. */
import type { EChartsOption } from 'echarts';
import type { ChatChartData } from './api';
import { type ChartConfig, cleanName, disparateScale, numberValue, seriesColor } from './visualizationEngine';
export function buildChartOption(data:ChatChartData,c:ChartConfig):EChartsOption{
 const rows=data.rows.map(r=>({r,label:String(r[c.xIndex]??'—')}));
 if(c.sort!=='none') rows.sort((a,b)=>(numberValue(a.r[c.yIndexes[0]])-numberValue(b.r[c.yIndexes[0]]))*(c.sort==='asc'?1:-1));
 const labels=rows.map(x=>x.label),ys=c.yIndexes;
 const metric=(i:number)=>data.columns[i];
 const values=(i:number)=>rows.map(x=>{const n=numberValue(x.r[i]);return Number.isFinite(n)?n:null;});
 const base:any={animationDuration:300,color:ys.map((i,k)=>seriesColor(c,metric(i),k)),
   title:{text:cleanName(c.title||'Visualization'),subtext:c.description||'',left:12,right:12,top:8,textStyle:{fontSize:13,overflow:'truncate'}},
   tooltip:{show:c.showTooltip,trigger:'axis',confine:true},
   legend:ys.length>1?{top:48,left:'center',type:'scroll',textStyle:{fontSize:11},formatter:cleanName}:undefined,
   grid:{top:ys.length>1?103:75,bottom:75,left:30,right:32,containLabel:true},
   toolbox:{right:10,top:8,feature:{dataZoom:{yAxisIndex:'none'},restore:{},saveAsImage:{pixelRatio:2}}},
 };
 const single=ys[0],color=(i:number,k:number)=>seriesColor(c,metric(i),k);
 const item=(i:number,k:number,type:string)=>({name:metric(i),type,data:values(i),itemStyle:{color:color(i,k)},
   label:{show:c.showLabels},smooth:c.smooth&&type==='line',emphasis:{focus:'series'}});
 if(['pie','donut','funnel','treemap'].includes(c.type)){
   const dat=rows.map((r,i)=>({name:r.label,value:values(single)[i]}));
   const subtype=c.type==='donut'?'pie':c.type;
   return {...base,tooltip:{show:c.showTooltip,trigger:'item',confine:true},legend:{type:'scroll',bottom:4},
     series:[{type:subtype,name:metric(single),data:dat,
       ...(subtype==='pie'?{radius:c.type==='donut'?['40%','65%']:'65%',center:['50%','53%']}:{}),
       label:{show:c.showLabels},top:subtype==='treemap'?92:undefined}] } as EChartsOption;
 }
 if(c.type==='sankey'){
   const categories=data.columns.map((_,i)=>i).filter(i=>i!==single);
   const to=categories.find(i=>i!==c.xIndex)??c.xIndex;
   const nodes=Array.from(new Set(rows.flatMap(x=>[x.label,String(x.r[to]??'—')]))).map(name=>({name}));
   return {...base,tooltip:{show:c.showTooltip,trigger:'item'},series:[{type:'sankey',top:100,bottom:20,data:nodes,
     links:rows.map(x=>({source:x.label,target:String(x.r[to]??'—'),value:Math.max(0,numberValue(x.r[single]))}))}] } as EChartsOption;
 }
 if(c.type==='heatmap'){
   const nums=values(single).map(n=>n??0);
   return {...base,grid:{top:100,bottom:90,left:125,right:30},xAxis:{type:'category',data:labels},yAxis:{type:'category',data:[metric(single)]},
     visualMap:{min:Math.min(...nums),max:Math.max(...nums),calculable:true,orient:'horizontal',left:'center',bottom:5},
     series:[{type:'heatmap',data:nums.map((v,i)=>[i,0,v]),label:{show:c.showLabels}}]} as EChartsOption;
 }
 if(c.type==='radar'){
   return {...base,tooltip:{show:c.showTooltip,trigger:'item'},legend:{bottom:0},
     radar:{indicator:labels.map((label,i)=>({name:label,max:Math.max(1,...ys.flatMap(y=>values(y).map(v=>Math.abs(v??0))))})),
       center:['50%','56%'],radius:'54%'},series:[{type:'radar',data:ys.map((y,k)=>({name:metric(y),value:values(y),lineStyle:{color:color(y,k)}}))}]} as EChartsOption;
 }
 if(c.type==='scatter'||c.type==='point-map'){
   const [a,b]=ys;
   return {...base,xAxis:{type:'value',name:cleanName(metric(a)),scale:true},yAxis:{type:'value',name:cleanName(metric(b)),scale:true},
     series:[{type:'scatter',symbolSize:12,data:rows.map(x=>[numberValue(x.r[a]),numberValue(x.r[b])]),itemStyle:{color:color(a,0)}}]} as EChartsOption;
 }
 const horizontal=c.type==='bar'||c.type==='stacked-bar';
 const dual=disparateScale(data.columns,ys,data.rows);
 if(horizontal&&dual){
   // One grid per measure: identical categories, independent zero-based axes.
   const n=ys.length; const gap=5,usable=78; const width=(usable-gap*(n-1))/n;
   return {...base,grid:ys.map((_,i)=>({left:`${15+i*(width+gap)}%`,width:`${width}%`,top:110,bottom:75,containLabel:false})),
     tooltip:{show:c.showTooltip,trigger:'item',confine:true},
     xAxis:ys.map((y,i)=>({type:'value',gridIndex:i,min:0,name:cleanName(metric(y)),nameLocation:'middle',nameGap:37,
       axisLabel:{fontSize:10}})),
     yAxis:ys.map((_,i)=>({type:'category',gridIndex:i,data:labels,inverse:true,
       axisLabel:{show:i===0,interval:0,width:120,overflow:'truncate'}})),
     series:ys.map((y,i)=>({...item(y,i,'bar'),xAxisIndex:i,yAxisIndex:i,barMaxWidth:22}))} as EChartsOption;
 }
 if(horizontal) return {...base,xAxis:{type:'value',min:0},yAxis:{type:'category',data:labels,inverse:true,axisLabel:{interval:0,width:140,overflow:'truncate'}},
   dataZoom:labels.length>18?[{type:'slider',yAxisIndex:0,start:0,end:Math.min(100,18/labels.length*100)}]:undefined,
   series:ys.map((y,i)=>({...item(y,i,'bar'),barMaxWidth:25,stack:c.type==='stacked-bar'?'total':undefined}))} as EChartsOption;
 return {...base,xAxis:{type:'category',data:labels,axisLabel:{rotate:labels.length>5?35:0,interval:0,hideOverlap:true}},
   yAxis:dual?ys.map((y,i)=>({type:'value',scale:true,position:i?'right':'left',name:cleanName(metric(y))})):{type:'value',scale:true},
   dataZoom:labels.length>30?[{type:'inside',xAxisIndex:0},{type:'slider',xAxisIndex:0}]:undefined,
   series:ys.map((y,i)=>({...item(y,i,'line'),yAxisIndex:dual?i:0,areaStyle:c.type==='area'?{opacity:0.2}:undefined}))} as EChartsOption;
}
