import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";

const staticDir = path.resolve("app/static");
const indexPath = path.join(staticDir, "index.html");

assert.ok(fs.existsSync(indexPath), "app/static/index.html does not exist");

const html = fs.readFileSync(indexPath, "utf8");
const match = html.match(/\/static\/assets\/([^"'?#\s]+\.js)/);
assert.ok(match, "app/static/index.html does not reference a /static/assets/*.js file");

const assetFile = path.join(staticDir, "assets", match[1]);
assert.ok(fs.existsSync(assetFile), `Referenced asset does not exist: ${assetFile}`);

console.log(`PASS: app/static/index.html references existing asset /static/assets/${match[1]}`);
