/**
 * "Best of": who of a clan, a country or a badge has the most of every stat, and the two behind them.
 *
 * The stat they are ranked by leads as a podium, then a card per stat in the type's own categories. Two ways to find
 * something in a pack's hundred stats: the search, which reads a stat's name, its category and everybody who holds a
 * place in it, and the leaders - who is first in the most of them - each of which narrows the page to what they lead.
 * All of it is in the URL, so "what Bob is the best at" is a link.
 */
import { Link } from "react-router-dom";

import { serverPath } from "../api/client";
import type { GroupBest as GroupBestPayload, GroupBestStat } from "../api/types";
import { useApi } from "../hooks/useApi";
import { useUrlState } from "../hooks/useUrlState";
import Podium from "./Podium";
import { Card, Empty, ErrorBox, SearchInput, Spinner, Tabs, Thumb, formatTypedValue } from "./ui";

const SEARCH = { best: "", in: "", leader: "" };
/** How many leaders are offered: past these, somebody is first in one stat or two, which the search finds. */
const LEADERS = 8;

export default function GroupBest({
  serverRef,
  code,
  targetName,
}: {
  serverRef: string;
  code: string;
  targetName: string;
}) {
  const [url, setUrl] = useUrlState(SEARCH);
  const { data, error, reload } = useApi<GroupBestPayload>(
    serverPath(serverRef, `/entities/${encodeURIComponent(code)}/${encodeURIComponent(targetName)}/best`),
  );
  if (error) return <ErrorBox error={error} onRetry={reload} />;
  if (!data) return <Spinner />;
  if (data.items.length === 0)
    return (
      <Card>
        <Empty>Nobody here has done anything that is ranked yet.</Empty>
      </Card>
    );

  const { members_type: members, leaders } = data;
  const hrefOf = (target: string) =>
    members.is_player
      ? `/servers/${serverRef}/players/${encodeURIComponent(target)}`
      : `/servers/${serverRef}/types/${encodeURIComponent(members.code)}/${encodeURIComponent(target)}`;
  // the whole ranking of the group by a stat is its Players tab, sorted by it
  const rankingOf = (stat: GroupBestStat) =>
    members.is_player
      ? `/servers/${serverRef}/types/${encodeURIComponent(code)}/${encodeURIComponent(targetName)}?stat=${encodeURIComponent(stat.stat_key)}`
      : null;

  const names = new Map(data.sections.map((section) => [section.key, section.name]));
  const words = url.best.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const leader = leaders.find((one) => one.target_name === url.leader);
  const found = data.items.filter((stat) => {
    if (leader && stat.holders[0].target_name !== leader.target_name) return false;
    const text = [stat.display_name, stat.stat_key, names.get(stat.section), ...stat.holders.map((one) => one.name)]
      .join(" ")
      .toLowerCase();
    return words.every((word) => text.includes(word));
  });
  const main = found.find((stat) => stat.stat_key === data.main_stat);
  const groups = data.sections
    .map((section) => ({
      ...section,
      stats: found.filter((stat) => stat.section === section.key && stat !== main),
    }))
    .filter((group) => group.stats.length > 0);
  // a category the search emptied has no tab to leave it by: all of them show then
  const chosen = groups.some((group) => group.key === url.in) ? url.in : "";
  const narrowed = words.length > 0 || leader !== undefined;

  return (
    <div className="stack">
      <Card bodyClassName="best-find">
        <SearchInput
          value={url.best}
          onChange={(value) => setUrl({ best: value })}
          placeholder={`Find a stat or a ${members.is_player ? "player" : "name"}`}
        />
        {leaders.length > 1 && (
          <div className="best-leaders" role="group" aria-label="Who is first in the most stats">
            <span className="muted">First in the most</span>
            {[...leaders.slice(0, LEADERS), ...(leader && leaders.indexOf(leader) >= LEADERS ? [leader] : [])].map((one) => (
              <button
                key={one.target_name}
                type="button"
                className="best-leader"
                aria-pressed={one === leader}
                title={`Only what ${one.name} is first in`}
                onClick={() => setUrl({ leader: one === leader ? "" : one.target_name })}
              >
                <Thumb src={one.image} name={one.name} size="xs" rounded={members.is_player} fit={members.image_fit} />
                <span className="truncate">{one.name}</span>
                <strong>{one.count}</strong>
              </button>
            ))}
          </div>
        )}
        {groups.length > 1 && (
          <Tabs
            asSwitch
            wrap
            label="Category"
            value={chosen}
            onChange={(next) => setUrl({ in: next })}
            options={[
              { value: "", label: "All", count: found.length },
              ...groups.map((group) => ({ value: group.key, label: group.name, count: group.stats.length })),
            ]}
          />
        )}
        {narrowed && (
          <p className="muted best-found" role="status">
            {found.length} of {data.items.length} stats
            {leader && <> that {leader.name} is first in</>}{" "}
            <button type="button" className="button quiet small" onClick={() => setUrl({ best: "", leader: "", in: "" })}>
              Show all
            </button>
          </p>
        )}
      </Card>

      {found.length === 0 && (
        <Card>
          <Empty>No stat and nobody by that name.</Empty>
        </Card>
      )}

      {main && !chosen && (
        <Card
          title={main.display_name}
          action={
            rankingOf(main) && (
              <Link className="button ghost small" to={rankingOf(main)!}>
                Whole ranking
              </Link>
            )
          }
        >
          <Podium
            compact
            className="best-podium"
            label={`The best by ${main.display_name}`}
            entries={main.holders.map((one, index) => ({
              key: one.target_name,
              place: index + 1,
              name: one.name,
              image: one.image,
              href: hrefOf(one.target_name),
              rounded: members.is_player,
              fit: members.image_fit,
              value: formatTypedValue(one.value, main.type),
            }))}
          />
        </Card>
      )}

      {groups
        .filter((group) => !chosen || group.key === chosen)
        .map((group) => (
          <section key={group.key} aria-label={group.name}>
            <h3 className="section-title">{group.name}</h3>
            <ul className="group-best">
              {group.stats.map((stat) => {
                const [best, ...behind] = stat.holders;
                const ranking = rankingOf(stat);
                return (
                  <li key={stat.stat_key} title={stat.description ?? undefined}>
                    <span className="group-best-stat">
                      {ranking ? <Link to={ranking}>{stat.display_name}</Link> : stat.display_name}
                    </span>
                    <span className="group-best-first">
                      <Thumb src={best.image} name={best.name} size="sm" rounded={members.is_player} fit={members.image_fit} />
                      <Link className="truncate" to={hrefOf(best.target_name)} title={best.name}>
                        {best.name}
                      </Link>
                      <strong>{formatTypedValue(best.value, stat.type)}</strong>
                    </span>
                    {behind.length > 0 && (
                      <ol className="group-best-behind" start={2}>
                        {behind.map((one, index) => (
                          <li key={one.target_name}>
                            <span aria-hidden="true">{index + 2}</span>
                            <Link className="truncate" to={hrefOf(one.target_name)} title={one.name}>
                              {one.name}
                            </Link>
                            <span>{formatTypedValue(one.value, stat.type)}</span>
                          </li>
                        ))}
                      </ol>
                    )}
                  </li>
                );
              })}
            </ul>
          </section>
        ))}
    </div>
  );
}
