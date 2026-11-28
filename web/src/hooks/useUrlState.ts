/**
 * A page's search kept in the address bar (#271), so a search is a link somebody can send.
 *
 * `defaults` names the fields and their empty values. A field that holds its default is left out of the URL, so
 * a page with nothing searched keeps a clean address, and a link that names only `?q=dolly` opens with every
 * other field at its default. Writes replace the history entry: typing in a search box is not a trail of
 * Back-button stops.
 *
 * Several changes in one handler compose. `setSearchParams` reads the params of the last render, so two calls
 * in a row would each start from the same URL and the second would undo the first (a "Clear filters" that
 * clears one filter). The latest URL this hook wrote is kept in a ref, and each write starts from it.
 *
 * One hook per component: two of them on a page each keep their own ref, so the rule above holds per hook. The
 * `update` it returns also takes keys outside `defaults` (a page's `stat` or `tab`), so a handler that
 * changes those and a search field at once can do it in one write.
 */
import { useCallback, useMemo, useRef } from "react";
import { useSearchParams } from "react-router-dom";

export type UrlChanges = Record<string, string | null | undefined>;

export function useUrlState<K extends string>(
  defaults: Record<K, string>,
): [Record<K, string>, (changes: UrlChanges) => void, URLSearchParams] {
  const [params, setParams] = useSearchParams();
  const latest = useRef(params);
  latest.current = params;
  const defaultsRef = useRef(defaults);
  defaultsRef.current = defaults;

  const values = useMemo(() => {
    const read = {} as Record<K, string>;
    for (const key of Object.keys(defaults) as K[]) read[key] = params.get(key) ?? defaults[key];
    return read;
    // the defaults are a page's constants: the params are what changes
  }, [params]);

  const update = useCallback(
    (changes: UrlChanges) => {
      const next = new URLSearchParams(latest.current);
      const known = defaultsRef.current as Record<string, string>;
      for (const [key, value] of Object.entries(changes)) {
        if (value === undefined || value === null || value === "" || value === known[key]) next.delete(key);
        else next.set(key, value);
      }
      if (next.toString() === latest.current.toString()) return;
      latest.current = next;
      setParams(next, { replace: true });
    },
    [setParams],
  );

  return [values, update, params];
}
