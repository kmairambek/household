import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import { t } from "../i18n";
import { offlineQuery, rememberQuery } from "../offline";
import type { QueryResult, State } from "../types";
import { errorText } from "../utils";

/** One page of a query, from the server or from the copy kept on this device. */
async function readPage(query: object, offset: number, state: State) {
  const body = offset ? { ...query, offset } : query;
  if (navigator.onLine === false) {
    const kept = offlineQuery(body);
    if (!kept)
      throw new Error(
        t("data.this_collection_is_not_in_your_offline_copy_connect_to_loa"),
      );
    return kept;
  }
  const result = await api<QueryResult>("/query", body);
  rememberQuery(body, result, state);
  return result;
}

/** An entry added meanwhile moves the others along, so one may arrive twice. */
function joined(before: QueryResult, next: QueryResult): QueryResult {
  const shown = new Set(before.rows.map((row) => row.key));
  return {
    ...next,
    rows: [...before.rows, ...next.rows.filter((row) => !shown.has(row.key))],
  };
}

/**
 * The answer to a query, and its next entries when someone asks for them. After a change in the
 * household it is read again, with as many pages as were on the screen.
 */
export function useEntries(query: string, state: State, wanted: boolean) {
  const [data, setData] = useState<QueryResult | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const pages = useRef({ query, count: 1 });
  const reading = useRef(0);

  useEffect(() => {
    if (!wanted) return;
    if (pages.current.query !== query) pages.current = { query, count: 1 };
    reading.current++; // Pages still on their way belong to an older answer.
    let stopped = false;
    const body = JSON.parse(query) as { limit: number };
    setError("");
    setBusy(false);
    void (async () => {
      try {
        let result = await readPage(body, 0, state);
        for (let page = 1; page < pages.current.count; page++) {
          if (!result.truncated || stopped) break;
          result = joined(
            result,
            await readPage(body, page * body.limit, state),
          );
        }
        if (!stopped) setData(result);
      } catch (failure) {
        if (!stopped) setError(errorText(failure));
      }
    })();
    return () => {
      stopped = true;
    };
  }, [query, state, wanted]);

  const more = async () => {
    if (busy || !data) return;
    const turn = reading.current;
    const body = JSON.parse(query) as { limit: number };
    setBusy(true);
    setError("");
    try {
      const next = await readPage(
        body,
        pages.current.count * body.limit,
        state,
      );
      if (turn !== reading.current) return;
      pages.current.count++;
      setData(joined(data, next));
    } catch (failure) {
      if (turn === reading.current) setError(errorText(failure));
    } finally {
      if (turn === reading.current) setBusy(false);
    }
  };
  return { data, error, busy, more };
}
