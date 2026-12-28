/** The sections of the dashboard and of a server's page (Website -> page sections). */
import { expect, test } from "vitest";

import type { WebsiteSettings } from "../src/api/types";
import { GUIDED, resolveSections } from "../src/site/pageSections";

const site = (changes: object) => ({ show_games: true, show_charts: true, page_sections: {}, ...changes }) as unknown as WebsiteSettings;

test("nothing stored is the default order", () => {
  expect(resolveSections(site({}), "server").map(({ id, mode }) => ({ id, mode }))).toEqual(GUIDED.server);
});

test("a stored list keeps its order, loses what is unknown and gains what it lacks", () => {
  const stored = [{ id: "gone", mode: "shown" }, { id: "charts", mode: "hidden" }, { id: "notice", mode: "shown" }];
  const shown = resolveSections(site({ page_sections: { dashboard: stored } }), "dashboard");
  const ids = shown.map((section) => section.id);
  expect(ids).not.toContain("gone");
  expect([...ids].sort()).toEqual(GUIDED.dashboard.map((section) => section.id).sort());
  expect(ids.indexOf("charts")).toBeLessThan(ids.indexOf("notice"));
  expect(shown.find((section) => section.id === "charts")!.mode).toBe("hidden");
});

test("the older Show games switch still hides the games", () => {
  expect(resolveSections(site({ show_games: false }), "dashboard").find((section) => section.id === "games")!.mode).toBe("hidden");
});
