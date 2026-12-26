#!/usr/bin/env node
/**
 * Fail the build if the shipped bundle contains something that looks like a secret.
 *
 * Vite inlines only VITE_* variables, so a leak here means either a secret was
 * prefixed VITE_ by mistake or one was pasted into source. The matched value is
 * never printed: only the pattern name and the file, so the log itself does not
 * become the leak.
 */
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";

const DIST = process.argv[2] ?? "dist";

const PATTERNS = [
  { name: "aws-access-key", re: /\bAKIA[0-9A-Z]{16}\b/ },
  { name: "stripe-live-key", re: /\bsk_live_[0-9A-Za-z]{16,}/ },
  { name: "github-token", re: /\bgh[pousr]_[0-9A-Za-z]{20,}/ },
  { name: "slack-token", re: /\bxox[abprs]-[0-9A-Za-z-]{10,}/ },
  { name: "private-key-block", re: /-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----/ },
  { name: "jwt", re: /\beyJhbGciOi[0-9A-Za-z_-]{10,}\.[0-9A-Za-z_-]{10,}/ },
  { name: "database-url", re: /\b(?:postgres|postgresql|mysql|mongodb):\/\/[^\s"'`]+:[^\s"'`@]+@/ },
  { name: "named-secret", re: /\b(?:JWT_SECRET|TOKEN_ENCRYPTION_KEY|POSTGRES_PASSWORD|DERIV_TOKEN|API_SECRET)\b/ },
];

function files(dir) {
  const found = [];
  for (const entry of readdirSync(dir)) {
    const path = join(dir, entry);
    if (statSync(path).isDirectory()) found.push(...files(path));
    else found.push(path);
  }
  return found;
}

let leaked = false;
let scanned = 0;

for (const path of files(DIST)) {
  const text = readFileSync(path, "utf8");
  scanned += 1;
  for (const { name, re } of PATTERNS) {
    if (re.test(text)) {
      leaked = true;
      console.error(`secret-shaped value in the bundle: ${name} in ${relative(DIST, path)}`);
    }
  }
}

if (leaked) {
  console.error("Refusing to ship this bundle. Remove the value and rebuild.");
  process.exit(1);
}

console.log(`Scanned ${scanned} built files: no secret-shaped values.`);
