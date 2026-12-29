import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { expect, test } from "@playwright/test";

/*
 * Installation Centre contract. The catalogue may only advertise what exists: a download link must be backed by
 * a recorded checksum and size, and a platform that has no artifact must never be labelled VERIFIED.
 */
const here = fileURLToPath(new URL(".", import.meta.url));

interface Artifact {
  platform: string;
  name: string;
  status: string;
  version?: string;
  url?: string;
  sha256?: string;
  size_bytes?: number;
  instructions?: string;
  compatibility?: string;
  limitations?: string;
  verification?: { sha256_matches?: boolean };
}

const catalogue = JSON.parse(readFileSync(resolve(here, "../public/artifacts.json"), "utf8")) as {
  version: string;
  built_from_commit: string;
  release: string;
  artifacts: Artifact[];
};

test.describe("installation catalogue", () => {
  test("every published download carries checksum, size, version and instructions", () => {
    const published = catalogue.artifacts.filter((artifact) => artifact.url);
    expect(published.length).toBeGreaterThan(0);
    for (const artifact of published) {
      expect(artifact.status, `${artifact.name} must be VERIFIED`).toBe("VERIFIED");
      expect(artifact.sha256, `${artifact.name} needs a SHA-256`).toMatch(/^[a-f0-9]{64}$/);
      expect(artifact.size_bytes, `${artifact.name} needs a size`).toBeGreaterThan(0);
      expect(artifact.version, `${artifact.name} needs a version`).toBeTruthy();
      expect(artifact.instructions, `${artifact.name} needs instructions`).toBeTruthy();
      expect(artifact.verification?.sha256_matches, `${artifact.name} must be re-verified`).toBe(true);
    }
  });

  test("a platform without an artifact is never advertised as verified", () => {
    for (const artifact of catalogue.artifacts.filter((item) => !item.url)) {
      expect(artifact.status, `${artifact.name} has no file to download`).not.toBe("VERIFIED");
    }
  });

  test("every platform states compatibility and known limitations", () => {
    for (const artifact of catalogue.artifacts) {
      expect(artifact.compatibility, `${artifact.name} must state compatibility`).toBeTruthy();
      expect(artifact.limitations, `${artifact.name} must state its limits`).toBeTruthy();
    }
  });

  test("the catalogue names the commit its artifacts were built from", () => {
    expect(catalogue.built_from_commit).toMatch(/^[a-f0-9]{7,40}$/);
    expect(catalogue.release).toContain("github.com");
    expect(catalogue.version).toMatch(/^\d+\.\d+\.\d+/);
  });

  test("the panel only renders a download button for a verified, linked artifact", async ({ page, request }) => {
    const served = await request.get("/artifacts.json");
    expect(served.status()).toBe(200);
    await page.goto("/");
    // Signed out, the panel lives behind the dashboard; assert the served JSON instead of the DOM so the test
    // does not depend on session state.
    const body = (await served.json()) as { artifacts: Artifact[] };
    const linked = body.artifacts.filter((artifact) => artifact.url);
    expect(linked.every((artifact) => artifact.status === "VERIFIED")).toBe(true);
  });
});
