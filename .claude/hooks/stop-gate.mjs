#!/usr/bin/env node
/**
 * Stop hook: a quality gate so Claude can't finish with failing checks.
 * Usage: node stop-gate.mjs [--if "<precondition>"] "<check 1>" "<check 2>" ...
 * - Runs only when the working tree differs from HEAD, and only once per distinct
 *   set of changes (the hash of the last passing state is kept in the git dir).
 * - A failing check exits 2, which sends its output back to Claude to fix.
 * - If Claude is already continuing because of this hook, it lets it stop, so it can't loop.
 * - --if: skip the gate when the precondition fails (e.g. the test runner isn't installed).
 */
import { execSync } from "node:child_process";
import { createHash } from "node:crypto";
import { readFileSync, statSync, writeFileSync } from "node:fs";
import { stdin } from "node:process";

const args = process.argv.slice(2);
let precondition = null;
if (args[0] === "--if") {
  precondition = args[1];
  args.splice(0, 2);
}

const raw = await new Promise((resolve) => {
  const chunks = [];
  stdin.setEncoding("utf8");
  stdin.on("data", (c) => chunks.push(c));
  stdin.on("end", () => resolve(chunks.join("")));
  stdin.on("error", () => resolve(""));
});
let payload = {};
try {
  payload = raw.trim() ? JSON.parse(raw) : {};
} catch {}
if (payload.stop_hook_active) process.exit(0);

const cwd = process.env.CLAUDE_PROJECT_DIR || payload.cwd || process.cwd();
const run = (cmd, timeout = 120000) =>
  execSync(cmd, { cwd, encoding: "utf8", stdio: ["ignore", "pipe", "pipe"], timeout, maxBuffer: 64 << 20 });

let state, stampFile;
try {
  const status = run("git status --porcelain=v1 -uall");
  if (!status.trim()) process.exit(0); // nothing changed, nothing to verify
  const hash = createHash("sha1").update(status).update(run("git diff HEAD"));
  // git diff doesn't cover untracked files, so fold in their size and modified time.
  // -z: NUL-separated and unquoted, so names like café.ts reach statSync as-is.
  for (const f of run("git ls-files -z --others --exclude-standard").split("\0").filter(Boolean)) {
    try {
      const s = statSync(`${cwd}/${f}`);
      hash.update(`${f}:${s.size}:${s.mtimeMs}\n`);
    } catch {}
  }
  state = hash.digest("hex");
  stampFile = run("git rev-parse --git-path claude-stop-gate").trim();
  stampFile = stampFile.match(/^[A-Za-z]:|^\//) ? stampFile : `${cwd}/${stampFile}`;
  if (readFileSync(stampFile, "utf8").trim() === state) process.exit(0);
} catch {
  if (!state) process.exit(0); // not a git repo or git failed: don't block
}

if (precondition) {
  try {
    run(precondition);
  } catch {
    process.exit(0);
  }
}

for (const cmd of args) {
  try {
    run(cmd, 600000);
  } catch (e) {
    const out = `${e.stdout || ""}${e.stderr || ""}`.trim().split("\n").slice(-40).join("\n");
    process.stderr.write(`Quality gate failed: \`${cmd}\`. Fix it before finishing.\n${out}\n`);
    process.exit(2);
  }
}
try {
  writeFileSync(stampFile, state);
} catch {}
process.exit(0);
