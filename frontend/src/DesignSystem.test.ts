/**
 * Design-system contract.
 *
 * These tests read the stylesheet as text and assert the properties the interface
 * promises: a single accent token, tabular figures for numbers, visible focus, 44px
 * targets and a 375px floor. They are cheap and they fail loudly if someone deletes a
 * rule that only shows up on a phone or under a keyboard.
 */
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

const css = readFileSync(join(process.cwd(), "src", "styles.css"), "utf8");

function token(name: string): string | null {
  const match = css.match(new RegExp(`--${name}:\\s*([^;]+);`));
  return match ? match[1].trim() : null;
}

describe("design tokens", () => {
  it("defines the colour tokens the components read", () => {
    for (const name of [
      "color-accent",
      "color-background",
      "color-surface",
      "color-text-primary",
      "color-border",
      "color-success",
      "color-error",
      "color-buy",
      "color-sell",
      "color-profit",
      "color-loss",
      "color-focus",
    ]) {
      expect(token(name), name).toBeTruthy();
    }
  });

  it("keeps one accent colour and aliases the legacy name to it", () => {
    expect(token("color-accent")).toBe(token("color-focus"));
    expect(token("lime")).toBe("var(--color-accent)");
  });

  it("keeps the accent dark enough to carry dark text", () => {
    const onAccent = token("color-on-accent") ?? "";
    const luminance = Number.parseInt(onAccent.slice(1, 3), 16);
    expect(luminance).toBeLessThan(0x30);
  });

  it("defines the type scale and the tap target", () => {
    expect(token("font-display")).toContain("Manrope");
    expect(token("font-mono")).toBeTruthy();
    expect(token("tap")).toBe("44px");
  });
});

describe("number rendering", () => {
  it("asks for tabular figures wherever a number changes", () => {
    expect(css).toMatch(/font-variant-numeric:\s*tabular-nums/);
    expect(css).toMatch(/\.stat-value[\s\S]{0,400}tabular-nums|tabular-nums[\s\S]{0,200}\.stat-value/);
  });
});

describe("interaction", () => {
  it("shows a focus ring for keyboard users", () => {
    expect(css).toMatch(/:focus-visible/);
    expect(css).toMatch(/outline:\s*2px solid var\(--color-focus\)/);
  });

  it("gives a busy button a spinner and a progress cursor", () => {
    expect(css).toMatch(/\[aria-busy="true"\]/);
    expect(css).toMatch(/@keyframes button-spin/);
    expect(css).toMatch(/cursor:\s*progress/);
  });

  it("styles disabled buttons as unavailable rather than hidden", () => {
    expect(css).toMatch(/\.button\[disabled\]\s*\{[^}]*opacity/);
  });
});

describe("responsive floor", () => {
  it("handles 900px and 640px breakpoints", () => {
    expect(css).toMatch(/@media \(max-width: 900px\)/);
    expect(css).toMatch(/@media \(max-width: 640px\)/);
  });

  it("uses 16px inputs on small screens so mobile browsers do not zoom", () => {
    const small = css.slice(css.indexOf("@media (max-width: 640px)"));
    expect(small).toMatch(/font-size:\s*16px/);
  });

  it("collapses the stats grid instead of forcing three columns", () => {
    expect(css).toMatch(/repeat\(auto-fit, minmax\(210px, 1fr\)\)/);
    const small = css.slice(css.indexOf("@media (max-width: 640px)"));
    expect(small).toMatch(/\.stats-grid\s*\{\s*grid-template-columns:\s*1fr/);
  });

  it("turns the sidebar into a horizontal strip below 900px", () => {
    const tablet = css.slice(css.indexOf("@media (max-width: 900px)"));
    expect(tablet).toMatch(/\.sidebar\s*\{[^}]*flex-direction:\s*row/);
    expect(tablet).toMatch(/overflow-x:\s*auto/);
  });

  it("keeps every target at least 44px on small screens", () => {
    const small = css.slice(css.indexOf("@media (max-width: 640px)"));
    expect(small).toMatch(/min-height:\s*var\(--tap\)/);
  });
});
