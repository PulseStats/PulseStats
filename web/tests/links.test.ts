/** What a link carries: the columns, the filters, the page to go back to, a SteamID. */
import { describe, expect, test } from "vitest";

import { readExtra, writeExtra } from "../src/components/ExtraColumns";
import { isSetInfoFilter, parseInfoFilter } from "../src/components/InfoFilters";
import { columnKey, decodeColumn, orderedColumns } from "../src/components/RankingColumns";
import { sectionKey } from "../src/components/SchemaForms";
import { safeNext } from "../src/components/SignInDialog";
import { searchSteam64 } from "../src/steamId";

test.each(["kills", "info:country", "@playtime", "member:kills", "member_avg:kills"])("the column %s is read and written back", (key) => {
  expect(columnKey(decodeColumn(key))).toBe(key);
});

test("a column that is no longer there is left out", () => {
  const stat = { stat_key: "kills", display_name: "Kills" } as never;
  const columns = [{ kind: "stat", key: "gone" }, { kind: "stat", key: "kills" }, { kind: "builtin", key: "playtime" }] as never;
  expect(orderedColumns({ columns, stats: [stat], infos: [] }).map(columnKey)).toEqual(["kills", "@playtime"]);
});

test("the reader's own columns: no empty one, twelve at most", () => {
  expect(readExtra("")).toEqual([]);
  expect(readExtra("kills,,info:country")).toEqual(["kills", "info:country"]);
  const many = Array.from({ length: 20 }, (_item, index) => `stat_${index}`);
  expect(readExtra(writeExtra(many))).toEqual(many.slice(0, 12));
});

describe("a filter on an info", () => {
  test("its value may hold colons", () => {
    expect(parseInfoFilter("url:has:https://a:b")).toEqual({ key: "url", op: "has", value: "https://a:b" });
    expect(parseInfoFilter("url")).toEqual({ key: "url", op: "", value: "" });
  });

  test("narrows nothing until its value is typed", () => {
    expect(isSetInfoFilter("country:is: ")).toBe(false);
    expect(isSetInfoFilter("country:is:FR")).toBe(true);
    expect(isSetInfoFilter("country:empty:")).toBe(true);
  });
});

test("signing in goes back to a page of this site only", () => {
  expect(safeNext("/servers/ze1?tab=stats")).toBe("/servers/ze1?tab=stats");
  for (const next of [null, "", "https://example.com", "//example.com", "/\\example.com", "javascript:alert(1)", "/login?next=/"])
    expect(safeNext(next), String(next)).toBeNull();
});

test("a category's key is made from its name", () => {
  expect(sectionKey("  Boss fights & co ")).toBe("boss_fights_co");
  expect(sectionKey("日本")).toBe("category");
});

describe("a SteamID in a search", () => {
  test.each([
    "76561198000000001",
    "STEAM_0:1:19867136",
    "[U:1:39734273]",
    "39734273",
    "https://steamcommunity.com/profiles/76561198000000001/",
  ])("%s", (text) => {
    expect(searchSteam64(text)).toBe("76561198000000001");
  });

  test("a name is not one", () => {
    for (const text of ["Alice", "", "0", "12345678901", "STEAM_0:2:1"]) expect(searchSteam64(text), text).toBeNull();
  });
});
