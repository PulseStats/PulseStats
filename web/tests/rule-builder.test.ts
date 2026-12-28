/** The rule form: which rules it can show, and what a branch keeps when it is edited. */
import { describe, expect, test } from "vitest";

import { branchAs, isSimpleBlock } from "../src/components/RuleBuilder";

describe("the rules the form can show", () => {
  test.each([
    ["an operation", { role: "attacker", increment: 1 }],
    ["flat branches, a label included", { increment: [{ if: "a", then: 1, label: "A" }, { else: 2 }] }],
    ["a role alone, between removing an operation and adding another", { role: "attacker" }],
    ["a message", { increment: 1, notification: { player: "+1", others: { key: "kill", enabled: true } } }],
  ])("%s", (_name, block) => {
    expect(isSimpleBlock(block)).toBe(true);
  });

  test.each([
    ["a list of blocks", [{ increment: 1 }]],
    ["a key it does not know", { increment: 1, loop: "x" }],
    ["branches inside a branch", { increment: [{ if: "a", then: [{ if: "b", then: 1 }] }] }],
    ["an operation on a variable", { increment: { variable: "x", value: 1 } }],
  ])("not %s", (_name, block) => {
    expect(isSimpleBlock(block)).toBe(false);
  });
});

test("a branch turned into another kind keeps its value and its label", () => {
  const row = { if: "event.headshot", then: 1500, label: "Headshot" };
  expect(branchAs(row, "elif")).toEqual({ elif: "event.headshot", then: 1500, label: "Headshot" });
  expect(branchAs(row, "else")).toEqual({ else: 1500, label: "Headshot" });
  expect(branchAs({ else: 0, label: "Other" }, "elif")).toEqual({ elif: "true", then: 0, label: "Other" });
});
