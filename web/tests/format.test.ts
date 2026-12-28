/** What is typed in a field, and how a value is printed. */
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import { formatAgo, formatDuration, formatTypedValue, parseTyped } from "../src/components/ui";

describe("parseTyped", () => {
  test("reads the type that is expected", () => {
    expect(parseTyped("12.5", "number")).toEqual({ value: 12.5 });
    expect(parseTyped("true", "boolean")).toEqual({ value: true });
    expect(parseTyped("[1, 2]", "array")).toEqual({ value: [1, 2] });
    expect(parseTyped("007", "string")).toEqual({ value: "007" });
    expect(parseTyped('"  quoted "', "string")).toEqual({ value: "  quoted " });
  });

  test("refuses the rest rather than guess", () => {
    for (const [text, kind] of [["", "number"], ["1,500", "number"], ["1", "boolean"], ["1e999", "number"], ["{}", "array"]] as const)
      expect(parseTyped(text, kind), `${text} as ${kind}`).toHaveProperty("error");
    expect(parseTyped("[1]", "unknown", { scalarOnly: true })).toHaveProperty("error");
  });

  test("takes a formula only where one is allowed", () => {
    expect(parseTyped("config.max * 2", "number", { formulas: true })).toEqual({ value: "config.max * 2" });
    expect(parseTyped("config.max * 2", "number")).toHaveProperty("error");
    expect(parseTyped("abc", "number", { formulas: true })).toHaveProperty("error");
  });
});

describe("printed values", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-06-15T12:00:00Z"));
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  test("a duration", () => {
    expect(formatDuration(0)).toBe("—");
    expect(formatDuration(59)).toBe("59s");
    expect(formatDuration(11520)).toBe("3h 12m");
    expect(formatDuration(3 * 86400 + 4 * 3600)).toBe("3d 4h");
    expect(formatDuration(61, true)).toBe("1m 1s");
  });

  test("how long ago, and how long until", () => {
    expect(formatAgo(null)).toBe("never");
    expect(formatAgo("2026-06-15T11:59:30Z")).toBe("just now");
    expect(formatAgo("2026-06-15T11:00:00Z")).toBe("1 hour ago");
    expect(formatAgo("2026-06-17T12:00:00Z")).toBe("in 2 days");
    expect(formatAgo("not a date")).toBe("not a date");
  });

  test("a stat by its type", () => {
    expect(formatTypedValue(null, "int")).toBe("—");
    expect(formatTypedValue(11520, "duration")).toBe("3h 12m");
    expect(formatTypedValue(0, "time")).toBe("never");
    expect(formatTypedValue(Date.parse("2026-06-15T10:00:00Z") / 1000, "time")).toBe("2 hours ago");
    expect(formatTypedValue(false, "bool")).toBe("no");
  });
});
