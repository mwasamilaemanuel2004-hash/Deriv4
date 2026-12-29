/*
 * Re-verifies every download the Installation Centre advertises: the link must answer 200, the byte size must
 * match, and the SHA-256 of the served file must equal the recorded one. Writes docs/artifacts-verification.json
 * so the claim is evidence, not prose.
 *
 *   node e2e/verify-artifacts.mjs [--no-download]
 *
 * --no-download only checks links and sizes (fast); the default also hashes the files.
 */
import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";

const here = fileURLToPath(new URL(".", import.meta.url));
const catalogue = JSON.parse(readFileSync(resolve(here, "../public/artifacts.json"), "utf8"));
const hashFiles = !process.argv.includes("--no-download");

const results = [];
for (const artifact of catalogue.artifacts) {
  if (!artifact.url) {
    results.push({ name: artifact.name, platform: artifact.platform, link: "not-published", ok: true });
    continue;
  }
  const entry = { name: artifact.name, platform: artifact.platform, url: artifact.url, sha256: artifact.sha256 };
  try {
    const head = await fetch(artifact.url, { method: "HEAD", redirect: "follow" });
    entry.status = head.status;
    entry.size_bytes = Number(head.headers.get("content-length") ?? 0);
    entry.size_matches = entry.size_bytes === artifact.size_bytes;
    if (head.status === 200 && hashFiles) {
      const response = await fetch(artifact.url, { redirect: "follow" });
      const buffer = Buffer.from(await response.arrayBuffer());
      entry.sha256_actual = createHash("sha256").update(buffer).digest("hex");
      entry.sha256_matches = entry.sha256_actual === artifact.sha256;
    }
    entry.ok = entry.status === 200 && entry.size_matches && (entry.sha256_matches ?? true);
  } catch (error) {
    entry.ok = false;
    entry.error = String(error).slice(0, 200);
  }
  results.push(entry);
}

const report = {
  generated_at: new Date().toISOString(),
  built_from_commit: catalogue.built_from_commit,
  release: catalogue.release,
  hashed_files: hashFiles,
  all_ok: results.every((entry) => entry.ok),
  artifacts: results,
};
const target = resolve(here, "../../docs/artifacts-verification.json");
writeFileSync(target, `${JSON.stringify(report, null, 2)}\n`);

for (const entry of results) {
  console.log(
    `${entry.ok ? "OK  " : "FAIL"} ${entry.platform.padEnd(9)} ${entry.link ?? `status=${entry.status} size=${entry.size_matches} sha=${entry.sha256_matches ?? "skipped"}`} ${entry.name}`,
  );
}
if (!report.all_ok) process.exit(1);
