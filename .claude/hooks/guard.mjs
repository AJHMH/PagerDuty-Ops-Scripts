#!/usr/bin/env node
/**
 * PreToolUse guard: Claude never makes live PagerDuty or ServiceNow writes.
 * A mutating command only writes without a prompt when given -y/--yes (cli.confirm refuses
 * on a non-interactive stdin otherwise), so blocking -y/--yes without --dry-run is enough.
 * Regex only, so it is fast and certain. Exit 2 blocks the call; anything unexpected allows it.
 */
import { stdin } from "node:process";

const PD_COMMAND_RE = /\bpd-[\w-]+|\bpd_\w+\.py\b|\bpagerduty_ops\b|update_service_notifications\.py/;
const YES_RE = /(?:^|\s)(?:--yes|-[a-zA-Z]*y[a-zA-Z]*)(?=\s|$)/;
const DRY_RUN_RE = /(?:^|\s)--dry-run(?=\s|$)/;

const raw = await new Promise((resolve) => {
  const chunks = [];
  stdin.setEncoding("utf8");
  stdin.on("data", (c) => chunks.push(c));
  stdin.on("end", () => resolve(chunks.join("")));
  stdin.on("error", () => resolve(""));
});
let cmd = "";
try {
  cmd = (raw.trim() ? JSON.parse(raw) : {}).tool_input?.command || "";
} catch {
  process.exit(0);
}
if (typeof cmd === "string" && PD_COMMAND_RE.test(cmd) && YES_RE.test(cmd) && !DRY_RUN_RE.test(cmd)) {
  process.stderr.write(
    "Blocked by .claude/hooks/guard.mjs: -y/--yes makes a live write. Run it with --dry-run and give the user the real command to run.\n",
  );
  process.exit(2);
}
process.exit(0);
