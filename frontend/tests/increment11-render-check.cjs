// From frontend: node tests/increment11-render-check.cjs
const assert = require("node:assert/strict");
const path = require("node:path");
const fs = require("node:fs");
const { buildSync } = require("esbuild");
const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");

const output = path.join(__dirname, ".increment11-render.cjs");
try {
  buildSync({
    stdin: { contents: "export {AccessPolicyNotice} from './src/pages/DataAccessPage';", resolveDir: path.join(__dirname, ".."), loader: "tsx" },
    bundle: true, platform: "node", format: "cjs", external: ["react", "react-dom"],
    define: { "import.meta.env": "{}" }, outfile: output,
  });
  const { AccessPolicyNotice } = require(output);
  const notice = mode => renderToStaticMarkup(React.createElement(AccessPolicyNotice, { mode }));
  const missing = notice("unavailable");
  assert(missing.includes('role="alert"') && missing.includes("missing or invalid"));
  const permissive = notice("permissive");
  assert(permissive.includes('role="alert"') && permissive.includes("has not been assigned"));
  assert.equal(notice("strict"), "");
  assert.equal(notice(undefined), "");
  console.log("PASS: missing and permissive policy warnings render; strict mode has no warning.");
} finally {
  fs.rmSync(output, { force: true });
}
