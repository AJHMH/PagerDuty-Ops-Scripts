#!/usr/bin/env node
/**
 * PreToolUse guard: Claude never makes live PagerDuty or ServiceNow writes.
 * A mutating command only writes without a prompt when given -y/--yes (cli.confirm refuses
 * on a non-interactive stdin otherwise), so blocking -y/--yes without --dry-run is enough.
 *
 * Each shell command is checked on its own: `pd-x --dry-run && pd-x -y` is blocked, because
 * --dry-run only affects the invocation that receives it. Quotes, escapes and grouping
 * characters are dropped before splitting into tokens, so `"--yes"`, `-y;` and `(pd-x -y)`
 * are seen as the shell would pass them. Deliberately simple and conservative: no network,
 * no model. Exit 2 blocks the call; unparseable input allows it.
 */
import { stdin } from "node:process";

const PD_COMMAND_RE = /\bpd-[\w-]+|\bpd_\w+\.py\b|\bpagerduty_ops\b|update_service_notifications\.py/;
// -y alone or in a short-flag group (-vy), and --yes or the abbreviations argparse accepts (--y, --ye).
const isYes = (t) => /^-[a-zA-Z]*y[a-zA-Z]*$/.test(t) || /^--y(?:es?)?$/.test(t);
const isDryRun = (t) => t === "--dry-run";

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
if (typeof cmd !== "string") process.exit(0);

// Split into separate commands on ; & | and newlines, then into tokens.
for (const segment of cmd.split(/[;&|\n\r]+/)) {
  if (!PD_COMMAND_RE.test(segment)) continue;
  const tokens = segment
    .replace(/["'`\\(){}]/g, "")
    .split(/[\s<>]+/)
    .filter(Boolean);
  if (tokens.some(isYes) && !tokens.some(isDryRun)) {
    process.stderr.write(
      "Blocked by .claude/hooks/guard.mjs: -y/--yes makes a live write. Run it with --dry-run and give the user the real command to run.\n",
    );
    process.exit(2);
  }
}
process.exit(0);
