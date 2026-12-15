// From frontend: node tests/increment10-render-check.cjs
const assert=require('node:assert/strict');const path=require('node:path');const fs=require('node:fs');
const {buildSync}=require('esbuild');const React=require('react');const{renderToStaticMarkup}=require('react-dom/server');
const output=path.join(__dirname,'.increment10-render.cjs');
try {
 buildSync({stdin:{contents:`export {geniePresentation} from './src/lib/geniePresentation';export {default as AnalyticalResponse} from './src/components/AnalyticalResponse';export {default as QueryOutcome} from './src/components/QueryOutcome';`,resolveDir:path.join(__dirname,'..'),loader:'tsx'},bundle:true,platform:'node',format:'cjs',external:['react','react-dom'],define:{'import.meta.env':'{}'},outfile:output});
 const {geniePresentation,AnalyticalResponse,QueryOutcome}=require(output);
 const clarification={query_executed:false,summary:'Which dataset?',columns:['answer'],rows:[['Which dataset?']]};
 const state=geniePresentation(clarification);assert(!state.hasRows&&!state.hasNumeric);assert.equal(state.outcome,'response_only');
 const banner=renderToStaticMarkup(React.createElement(QueryOutcome,{status:state.outcome}));assert(banner.includes('no data query confirmed'));assert(!banner.includes('Execution complete'));
 const textOnly={query_executed:true,columns:['Region'],rows:[['West'],['East']]};assert(geniePresentation(textOnly).hasRows);assert(!geniePresentation(textOnly).hasNumeric);
 const textHtml=renderToStaticMarkup(React.createElement(AnalyticalResponse,{token:'test',summary:null,data:textOnly,sql:null}));assert(textHtml.includes('Result table'));assert(!textHtml.includes('Apache ECharts'));assert(!textHtml.includes('Select at least one valid numeric metric'));
 const numeric={query_executed:true,columns:['Count'],rows:[['12']]};assert(geniePresentation(numeric).hasNumeric);
 const empty={query_executed:true,columns:['Count'],rows:[]};assert.equal(geniePresentation(empty).outcome,'no_results');assert(!geniePresentation(empty).hasNumeric);
 console.log('PASS: clarification, text-only, numeric and empty results have distinct presentation.');
} finally {fs.rmSync(output,{force:true});}
