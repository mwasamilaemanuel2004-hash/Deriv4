import { execFileSync } from "node:child_process";
import { mkdtempSync, mkdirSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { describe, expect, it } from "vitest";

const script = resolve(import.meta.dirname, "check-bundle-secrets.mjs");

function bundle(files) {
  const root = mkdtempSync(join(tmpdir(), "bundle-"));
  for (const [name, content] of Object.entries(files)) {
    const path = join(root, name);
    mkdirSync(join(path, ".."), { recursive: true });
    writeFileSync(path, content);
  }
  return root;
}

function run(dist) {
  try {
    const output = execFileSync("node", [script, dist], { encoding: "utf8", stdio: "pipe" });
    return { code: 0, output };
  } catch (error) {
    const failure = error;
    return { code: failure.status ?? 1, output: `${failure.stdout ?? ""}${failure.stderr ?? ""}` };
  }
}

describe("bundle secret scan", () => {
  it("passes a clean bundle", () => {
    const result = run(bundle({ "assets/index.js": "const a = 1; console.log(a);" }));
    expect(result.code).toBe(0);
    expect(result.output).toContain("no secret-shaped values");
  });

  it("fails on a planted JWT and names the pattern, not the value", () => {
    const jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcdefghijklmnop";
    const result = run(bundle({ "assets/index.js": `const t = "${jwt}";` }));
    expect(result.code).toBe(1);
    expect(result.output).toContain("jwt");
    expect(result.output).not.toContain(jwt);
  });

  it("fails on a database URL with a password", () => {
    const result = run(bundle({ "assets/index.js": 'const u = "postgresql://deriv:hunter2@db:5432/deriv";' }));
    expect(result.code).toBe(1);
    expect(result.output).toContain("database-url");
    expect(result.output).not.toContain("hunter2");
  });

  it("fails when a secret's own name reaches the bundle", () => {
    const result = run(bundle({ "assets/index.js": 'const k = "TOKEN_ENCRYPTION_KEY";' }));
    expect(result.code).toBe(1);
    expect(result.output).toContain("named-secret");
  });

  it("scans nested directories", () => {
    const result = run(bundle({ "assets/chunks/vendor.js": "-----BEGIN RSA PRIVATE KEY-----" }));
    expect(result.code).toBe(1);
    expect(result.output).toContain("private-key-block");
    expect(result.output).toContain("vendor.js");
  });
});
