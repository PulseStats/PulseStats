/** The formula editor: a value it shows and gives back untouched is the same value. */
import { describe, expect, test } from "vitest";

import {
  branchesOf,
  composeConditions,
  modeOf,
  parseConditions,
  rowsOf,
  typedValue,
  valueProblem,
  valueText,
} from "../src/components/FormulaValueEditor";

describe("a value as the text of a field", () => {
  test.each([1500, 1234567.891, 0.125, -0.005, 0, true, false, "event.damage * 2", "config.max"])("%s comes back as it was", (value) => {
    expect(typedValue(valueText(value))).toBe(value);
  });

  test("nothing is an empty field", () => {
    expect(valueText(null)).toBe("");
    expect(valueText(undefined)).toBe("");
  });
});

test("branches come back as they were, numbers, booleans and labels included", () => {
  const value = [
    { if: "event.headshot", then: 1500, label: "Headshot" },
    { elif: "event.damage > 10", then: 0.125 },
    { elif: "event.last", then: false },
    { else: "config.base * 2", label: "Other" },
  ];
  expect(branchesOf(rowsOf(value)!)).toEqual(value);
});

test("a message that looks like a number stays a text", () => {
  expect(branchesOf(rowsOf([{ if: "a", then: "10" }, { else: "20" }])!, true)).toEqual([{ if: "a", then: "10" }, { else: "20" }]);
});

describe("a one-line `a if b else c`", () => {
  test("is read as cases and written back", () => {
    const text = "2 if event.headshot else 3 if event.knife else 1";
    const parsed = parseConditions(text)!;
    expect(parsed).toEqual({
      branches: [
        { then: "2", when: "event.headshot" },
        { then: "3", when: "event.knife" },
      ],
      otherwise: "1",
    });
    expect(composeConditions(parsed)).toBe(text);
  });

  test("leaves alone an if in quotes or in brackets", () => {
    expect(parseConditions("'one if two else three'")).toBeNull();
    expect(parseConditions("max((1 if a else 2), 3)")).toBeNull();
    expect(parseConditions("(1 if a else 2)")).toEqual({ branches: [{ then: "1", when: "a" }], otherwise: "2" });
  });
});

test("the editor opens in the mode of the value", () => {
  expect(modeOf(1500)).toBe("number");
  expect(modeOf("-2.5")).toBe("number");
  expect(modeOf([{ if: "a", then: 1 }, { else: 2 }])).toBe("branches");
  expect(modeOf("1 if a else 2")).toBe("branches");
  expect(modeOf("event.damage * 2")).toBe("expression");
});

test("what is missing is said before the save", () => {
  expect(valueProblem(0)).toBeNull();
  expect(valueProblem(" ")).toBe("Write a value.");
  expect(valueProblem([{ if: "a", then: 1 }, { else: 2 }])).toBeNull();
  expect(valueProblem([{ if: "", then: 1 }, { else: 2 }])).toBe("Every case needs a condition and a value.");
  expect(valueProblem([{ if: "a", then: 1 }])).toBe("Say what the value is otherwise.");
});
