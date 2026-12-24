#!/usr/bin/env node
// Build gate: scan the built bundle for secrets/backend URLs and source for unsafe HTML.
import { readFileSync, readdirSync, statSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { join, relative, extname } from "node:path";

const root = fileURLToPath(new URL("..", import.meta.url));
const distDir = join(root, "dist");
const srcDir = join(root, "src");

function walk(dir) {
  const out = [];
  for (const entry of readdirSync(dir)) {
    const full = join(dir, entry);
    if (statSync(full).isDirectory()) out.push(...walk(full));
    else out.push(full);
  }
  return out;
}

const findings = [];
const bundlePatterns = [
  ["postgres connection string", /postgres(?:ql)?:\/\//i],
  ["redis connection string", /redis:\/\//i],
  ["compose database credential", /agent:agent@/],
  ["test runtime token literal", /runtime-token/],
  ["console token env key", /CONSOLE_API_TOKEN/],
  ["hard-coded bearer token", /Bearer\s+[A-Za-z0-9._-]{8,}/],
];
const sourcePatterns = [
  ["dangerouslySetInnerHTML", /dangerouslySetInnerHTML/],
  ["innerHTML assignment", /\.innerHTML\b/],
  ["document.write", /document\.write\s*\(/],
];

let distFiles = [];
let srcFiles = [];
try {
  distFiles = walk(distDir);
} catch {
  console.error("bundle scan failed: dist/ is missing (run vite build first)");
  process.exit(1);
}
try {
  srcFiles = walk(srcDir).filter((file) => [".ts", ".tsx"].includes(extname(file)));
} catch {
  console.error("bundle scan failed: src/ is missing");
  process.exit(1);
}

for (const file of distFiles.filter((name) => /\.(js|html|css)$/.test(name))) {
  const text = readFileSync(file, "utf8");
  for (const [label, pattern] of bundlePatterns) {
    if (pattern.test(text)) {
      findings.push(`${relative(root, file)}: ${label}`);
    }
  }
}

const configPath = join(distDir, "config.js");
try {
  const config = readFileSync(configPath, "utf8");
  if (!/window\.__CONSOLE_CONFIG__\s*=/.test(config)) {
    findings.push("dist/config.js: missing window.__CONSOLE_CONFIG__");
  }
  if (!/apiToken:\s*""/.test(config)) {
    findings.push('dist/config.js: default apiToken must be empty');
  }
} catch {
  findings.push("dist/config.js: missing");
}

for (const file of srcFiles) {
  const text = readFileSync(file, "utf8");
  for (const [label, pattern] of sourcePatterns) {
    if (pattern.test(text)) {
      findings.push(`${relative(root, file)}: ${label}`);
    }
  }
}

if (findings.length > 0) {
  console.error("bundle scan failed:");
  for (const finding of findings) console.error(` - ${finding}`);
  process.exit(1);
}

console.log(
  `bundle scan ok: ${distFiles.length} dist files, ${srcFiles.length} source files, 0 secret/HTML findings`,
);
