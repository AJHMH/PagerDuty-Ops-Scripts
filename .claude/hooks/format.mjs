#!/usr/bin/env node
/**
 * PostToolUse: run `ruff check --fix` on a Python file Claude just wrote, the same fix the
 * pre-commit hook applies. Not `ruff format`, which pre-commit doesn't run and would reflow
 * whole files. Never blocks: if ruff isn't installed or fails, pre-commit still catches it.
 */
import { execFileSync } from "node:child_process";
import { existsSync } from "node:fs";
import { stdin } from "node:process";

const raw = await new Promise((resolve) => {
  const chunks = [];
  stdin.setEncoding("utf8");
  stdin.on("data", (c) => chunks.push(c));
  stdin.on("end", () => resolve(chunks.join("")));
  stdin.on("error", () => resolve(""));
});
try {
  const payload = JSON.parse(raw);
  const file = payload.tool_input?.file_path;
  const cwd = process.env.CLAUDE_PROJECT_DIR || payload.cwd || process.cwd();
  if (typeof file === "string" && file.endsWith(".py") && existsSync(file)) {
    execFileSync("python", ["-m", "ruff", "check", "--fix", "--quiet", file], {
      cwd,
      stdio: "ignore",
      timeout: 20000,
    });
  }
} catch {}
process.exit(0);
