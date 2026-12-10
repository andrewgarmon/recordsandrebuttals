// Reads changed paths (one per line) on stdin; exits 1, naming them, if any is
// protected (PROTECTED_PATHS in discord-bot/src/shared.js).
import { readFileSync } from "node:fs";
import { isProtected } from "../../discord-bot/src/shared.js";

const bad = readFileSync(0, "utf8").split("\n").filter((p) => p && isProtected(p));
if (bad.length) {
  console.error(`Protected paths changed:\n${bad.join("\n")}`);
  process.exit(1);
}
