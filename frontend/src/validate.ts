/*
 * Runtime validation for API payloads.
 *
 * The client is the trust boundary: whatever the network hands back is unknown. Validators describe the exact
 * shape the UI relies on, and anything else becomes a reported problem instead of a value the render code
 * trips over. Money is deliberately strict — a balance that does not parse is a problem, never a zero.
 */

export type Result<T> = { ok: true; data: T } | { ok: false; problems: string[] };

export interface Validator<T> {
  (value: unknown, path?: string): Result<T>;
}

const MAX_PROBLEMS = 12;

/**
 * Shape only, never content: these strings end up in the support log, which the user may paste elsewhere, so a
 * balance or a token must not travel with them.
 */
function describe(value: unknown): string {
  if (value === null) return "null";
  if (Array.isArray(value)) return `array(${value.length})`;
  if (typeof value === "string") return `string(length ${value.length})`;
  if (typeof value === "number") return Number.isFinite(value) ? "number" : "number(non-finite)";
  return typeof value;
}

function problem(path: string, expected: string, value: unknown): Result<never> {
  return { ok: false, problems: [`${path || "$"}: expected ${expected}, got ${describe(value)}`] };
}

class Collector {
  readonly problems: string[] = [];

  add(path: string, message: string) {
    if (this.problems.length < MAX_PROBLEMS) this.problems.push(`${path || "$"}: ${message}`);
    else if (this.problems.length === MAX_PROBLEMS) this.problems.push("…further problems omitted");
  }

  result<T>(data: T): Result<T> {
    return this.problems.length ? { ok: false, problems: this.problems } : { ok: true, data };
  }
}

export const v = {
  string(): Validator<string> {
    return (value, path = "$") => (typeof value === "string" ? { ok: true, data: value } : problem(path, "string", value));
  },

  nonEmptyString(): Validator<string> {
    return (value, path = "$") =>
      typeof value === "string" && value.trim().length > 0
        ? { ok: true, data: value }
        : problem(path, "non-empty string", value);
  },

  number(): Validator<number> {
    return (value, path = "$") =>
      typeof value === "number" && Number.isFinite(value) ? { ok: true, data: value } : problem(path, "finite number", value);
  },

  integer(): Validator<number> {
    return (value, path = "$") =>
      typeof value === "number" && Number.isInteger(value) ? { ok: true, data: value } : problem(path, "integer", value);
  },

  boolean(): Validator<boolean> {
    return (value, path = "$") => (typeof value === "boolean" ? { ok: true, data: value } : problem(path, "boolean", value));
  },

  /**
   * Money arrives as a decimal string (Pydantic serialises Decimal that way). A number is accepted because JSON
   * has no decimal type, but the value must be finite and is normalised to a string. Anything else is a problem,
   * so a missing balance can never be rendered as 0.
   */
  decimal(): Validator<string> {
    return (value, path = "$") => {
      if (typeof value === "number" && Number.isFinite(value)) return { ok: true, data: String(value) };
      if (typeof value === "string" && /^-?\d+(\.\d+)?([eE][-+]?\d+)?$/.test(value.trim())) {
        return Number.isFinite(Number(value)) ? { ok: true, data: value.trim() } : problem(path, "finite decimal", value);
      }
      return problem(path, "decimal string", value);
    };
  },

  literal<const T extends string | number | boolean>(expected: T): Validator<T> {
    return (value, path = "$") => (value === expected ? { ok: true, data: expected } : problem(path, String(expected), value));
  },

  oneOf<const T extends string>(allowed: readonly T[]): Validator<T> {
    return (value, path = "$") =>
      typeof value === "string" && (allowed as readonly string[]).includes(value)
        ? { ok: true, data: value as T }
        : problem(path, `one of ${allowed.join("|")}`, value);
  },

  nullable<T>(inner: Validator<T>): Validator<T | null> {
    return (value, path = "$") => (value === null ? { ok: true, data: null } : inner(value, path));
  },

  array<T>(inner: Validator<T>): Validator<T[]> {
    return (value, path = "$") => {
      if (!Array.isArray(value)) return problem(path, "array", value);
      const collector = new Collector();
      const data: T[] = [];
      value.forEach((item, index) => {
        const result = inner(item, `${path}[${index}]`);
        if (result.ok) data.push(result.data);
        else result.problems.forEach((line) => collector.add("", line));
      });
      return collector.result(data);
    };
  },

  record<T>(inner: Validator<T>): Validator<Record<string, T>> {
    return (value, path = "$") => {
      if (typeof value !== "object" || value === null || Array.isArray(value)) return problem(path, "object", value);
      const collector = new Collector();
      const data: Record<string, T> = {};
      for (const [key, item] of Object.entries(value as Record<string, unknown>)) {
        const result = inner(item, `${path}.${key}`);
        if (result.ok) data[key] = result.data;
        else result.problems.forEach((line) => collector.add("", line));
      }
      return collector.result(data);
    };
  },

  /** Unknown keys are dropped so a payload cannot smuggle extra fields into the UI state. */
  object<S extends Record<string, Validator<unknown>>>(shape: S): Validator<{ [K in keyof S]: ReturnType<S[K]> extends Result<infer U> ? U : never }> {
    type Out = { [K in keyof S]: ReturnType<S[K]> extends Result<infer U> ? U : never };
    return (value, path = "$") => {
      if (typeof value !== "object" || value === null || Array.isArray(value)) return problem(path, "object", value);
      const collector = new Collector();
      const data: Record<string, unknown> = {};
      const source = value as Record<string, unknown>;
      for (const [key, validator] of Object.entries(shape)) {
        const fieldPath = path === "$" ? key : `${path}.${key}`;
        const result = (validator as Validator<unknown>)(source[key], fieldPath);
        if (result.ok) data[key] = result.data;
        else result.problems.forEach((line) => collector.add("", line));
      }
      return collector.result(data as Out);
    };
  },
};

/** Marks a field as allowed to be absent; the key is then omitted from the validated object. */
export function optional<T>(inner: Validator<T>): Validator<T | undefined> {
  return (value, path = "$") => (value === undefined ? { ok: true, data: undefined } : inner(value, path));
}

export function optionalNullable<T>(inner: Validator<T>): Validator<T | null> {
  return (value, path = "$") => (value === undefined || value === null ? { ok: true, data: value ?? null } : inner(value, path));
}

export function arrayOfStrings(): Validator<string[]> {
  return v.array(v.string());
}

export function summarize(problems: string[], limit = 3): string {
  const head = problems.slice(0, limit).join("; ");
  return problems.length > limit ? `${head}; +${problems.length - limit} more` : head;
}
