// From frontend: node tests/increment08-render-check.cjs
const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');
const { buildSync } = require('esbuild');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const output = path.join(__dirname, '.increment08-render.cjs');
try {
  buildSync({ stdin: { contents: `export { MyReviewList } from './src/components/MyGovernance';
    export { ConnectionStatusView } from './src/components/ConnectionStatus';
    export { default as GovernancePanel } from './src/components/GovernancePanel';`, resolveDir: path.join(__dirname, '..'), loader: 'tsx' },
    bundle: true, platform: 'node', format: 'cjs', external: ['react', 'react-dom'],
    define: { 'import.meta.env': '{}' }, outfile: output });
  const { MyReviewList, ConnectionStatusView, GovernancePanel } = require(output);
  const html = renderToStaticMarkup(React.createElement(MyReviewList, { reviews: ['pending','hold','approved','rejected'].map((status, id) => ({
    id: String(id), question: '<script>private question</script>', status, created_at: '2026-10-25', reviewed_at: null, decision_note: 'Reviewed safely',
  })) }));
  for (const label of ['Waiting for review','On hold','Approved','Rejected']) assert(html.includes(label));
  assert(!html.includes('<script>')); assert(!html.includes('<button')); assert(html.includes('Reviewer note:'));
  const member = renderToStaticMarkup(React.createElement(GovernancePanel, { token: 'test', lastResult: null, userId: 'member', canAudit: false, canReview: false, onClose: () => {} }));
  assert(member.includes('My requests')); assert(!member.includes('Review queue')); assert(!member.includes('Tenant activity'));
  const reviewer = renderToStaticMarkup(React.createElement(GovernancePanel, { token: 'test', lastResult: null, userId: 'reviewer', canAudit: false, canReview: true, onClose: () => {} }));
  assert(reviewer.includes('Review queue')); assert(!reviewer.includes('Tenant activity'));
  const context = renderToStaticMarkup(React.createElement(ConnectionStatusView, { context: { mode: 'company', message: 'Using company connection', genie_message: 'Genie uses company permissions', live_verified: false } }));
  assert(context.includes('Using company connection')); assert(context.includes('live availability is checked when you query'));
  console.log('PASS: own review states, safe text, permission-based navigation and honest connection messages render.');
} finally { fs.rmSync(output, { force: true }); }
