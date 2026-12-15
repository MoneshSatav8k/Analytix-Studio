// Run from frontend: node tests/increment06-render-check.cjs
const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');
const { buildSync } = require('esbuild');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const output = path.join(__dirname, '.increment06-render.cjs');
try {
  buildSync({ entryPoints: [path.join(__dirname, '../src/components/QueryOutcome.tsx')], bundle: true,
    platform: 'node', format: 'cjs', external: ['react', 'react-dom'], outfile: output });
  const QueryOutcome = require(output).default;
  const states = {
    query_completed: 'Governed query completed', no_results: 'no matching records',
    access_denied: 'Data access denied', query_failed: 'Query failed',
    connection_unavailable: 'Data source unavailable', general_explanation: 'no governed query executed',
    review_required: 'explanation pending review',
  };
  for (const [status, expected] of Object.entries(states)) {
    const html = renderToStaticMarkup(React.createElement(QueryOutcome, { status }));
    assert(html.includes(expected));
    assert(!html.includes('Execution complete'));
  }
  const historical = renderToStaticMarkup(React.createElement(QueryOutcome));
  assert(historical.includes('execution status not recorded'));
  const events = renderToStaticMarkup(React.createElement(QueryOutcome, {
    status: 'query_completed', events: ['Governed query executed', 'Result received'],
  }));
  assert(events.includes('Recorded execution events'));
  assert(!events.includes('Finding the right data'));
  console.log('PASS: query outcomes render without fabricated stages or false completion.');
} finally {
  fs.rmSync(output, { force: true });
}
