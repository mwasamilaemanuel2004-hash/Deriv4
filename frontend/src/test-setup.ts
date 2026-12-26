import "@testing-library/jest-dom/vitest";
import { afterEach } from "vitest";

// jsdom has no cookie jar tied to fetch, so tests set document.cookie directly and clear it per test.
afterEach(() => {
  document.cookie = "deriv4_csrf=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/";
});
