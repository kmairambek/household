import { useEffect, useState } from "react";
import { isTelegramEntry } from "./telegram";
const views = new Set([
  "home",
  "data",
  "activity",
  "reminders",
  "settings",
  "household",
  "account",
  "connections",
  "installation",
  "search",
  "templates",
  "spaces",
  "more",
  "removed",
  "new_collection",
  "new_page",
]);
export type HouseholdRoute = {
  householdId: string | null;
  view: string;
  path: string;
};
export function parseRoute(path = window.location.pathname): HouseholdRoute {
  const parts = path
    .split("/")
    .filter(Boolean)
    .map((part) => {
      try {
        return decodeURIComponent(part);
      } catch {
        return "";
      }
    });
  if (parts[0] === "tg") parts.shift();
  if (parts[0] !== "h" || !parts[1])
    return { householdId: null, view: "home", path };
  const view =
    parts[2] === "space" && parts[3]
      ? `page:${parts[3]}`
      : parts[2] === "record" && parts[3]
        ? `record:${parts[3]}`
        : views.has(parts[2])
          ? parts[2]
          : "home";
  return { householdId: parts[1], view, path };
}
export function routePath(householdId: string, view: string) {
  const prefix = `${isTelegramEntry() ? "/tg" : ""}/h/${encodeURIComponent(householdId)}`;
  return view.startsWith("page:")
    ? `${prefix}/space/${encodeURIComponent(view.slice(5))}`
    : view.startsWith("record:")
      ? `${prefix}/record/${encodeURIComponent(view.slice(7))}`
      : `${prefix}/${views.has(view) ? view : "home"}`;
}
export function writeRoute(householdId: string, view: string, replace = false) {
  const path = routePath(householdId, view);
  if (path === window.location.pathname) return;
  window.history[replace ? "replaceState" : "pushState"]({}, "", path);
  window.dispatchEvent(new PopStateEvent("popstate"));
}
export function useHouseholdRoute() {
  const [route, setRoute] = useState(() => parseRoute());
  useEffect(() => {
    const change = () => setRoute(parseRoute());
    window.addEventListener("popstate", change);
    return () => window.removeEventListener("popstate", change);
  }, []);
  return route;
}
