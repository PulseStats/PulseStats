/**
 * A page drawn as the operator arranged it (Website page, site/pageSections.ts): its sections in their order,
 * each shown, folded behind its title (a Disclosure, opened with a click and remembered per browser) or left out.
 *
 * The page hands over what each section draws, by id; this decides where it goes. Two things are worked out from
 * the arrangement rather than set one by one: the sections about the past (the totals, the counts) get a heading
 * of their own where they close the page after the live ones, and the half-width cards that follow each other share a row.
 *
 * A section the page draws as nothing for this viewer (no permission, no data) takes no room, folded or not.
 */
import { Fragment, type ReactNode } from "react";

import type { SectionPage } from "../api/types";
import { resolveSections } from "../site/pageSections";
import { useSite } from "../site/SiteContext";
import { Disclosure } from "./ui";

export default function PageSections({
  page,
  render,
  numbersHeading,
  foldsItself = [],
}: {
  page: SectionPage;
  /** What one section draws; `folded` is only passed to the ids in `foldsItself`. */
  render: (id: string, folded: boolean) => ReactNode;
  /** The heading over the sections about the past, where they follow the live ones. */
  numbersHeading: string;
  /** Sections that fold in their own way (the dashboard's graphs: one fold per server). */
  foldsItself?: string[];
}) {
  const { site } = useSite();
  const blocks: ReactNode[] = [];
  let halves: ReactNode[] = [];
  let sawLive = false;
  let inNumbers = false;
  const flush = () => {
    if (halves.length) {
      blocks.push(
        <div key={`row-${blocks.length}`} className="grid wide section-row">
          {halves}
        </div>,
      );
      halves = [];
    }
  };

  const visible = resolveSections(site, page).filter((section) => section.mode !== "hidden");
  // the heading goes over the numbers only where they close the page: in the original order they sit among the
  // live sections, and a heading in the middle of those would be a heading over nothing in particular
  const lastLive = visible.map((section) => !section.numbers).lastIndexOf(true);
  for (const [index, section] of visible.entries()) {
    const folded = section.mode === "folded";
    const selfFolding = foldsItself.includes(section.id);
    const node = render(section.id, folded && selfFolding);
    if (node === null || node === undefined || node === false) continue;
    const drawn =
      folded && !selfFolding ? (
        <Disclosure
          key={section.id}
          id={`${page}-${section.id}`}
          title={section.label}
          // a visitor's line, not the editor's: what opening it shows
          summary={section.teaser}
          className="folded-section"
        >
          {node}
        </Disclosure>
      ) : (
        <Fragment key={section.id}>{node}</Fragment>
      );
    if (section.numbers && sawLive && !inNumbers && index > lastLive) {
      flush();
      blocks.push(
        <h2 key={`heading-${section.id}`} className="page-section-title">
          {numbersHeading}
        </h2>,
      );
    }
    inNumbers = Boolean(section.numbers);
    if (!section.numbers) sawLive = true;
    if (section.half) halves.push(drawn);
    else {
      flush();
      blocks.push(drawn);
    }
  }
  flush();
  return <>{blocks}</>;
}
