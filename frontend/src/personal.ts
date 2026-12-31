import { withoutLoneRails } from "./configuration";
import type { Filter } from "./queryGrammar";
import type { Component, PageDef, Resource, State } from "./types";

/** One person's settings for a block on a shared page. */
export type BlockView = { key: string; hidden: boolean; where: Filter[] };
export type PageView = Resource<{ page_key: string; components: BlockView[] }>;
export type Arranged = {
  component: Component;
  hidden: boolean;
  where: Filter[];
};

export const viewOf = (state: State, pageKey: string) =>
  state.resources.find(
    (r) => r.kind === "view" && r.body.page_key === pageKey,
  ) as PageView | undefined;

/** Blocks in this person's order. A block added later follows the one it follows for everybody. */
export function arranged(page: Resource<PageDef>, view?: PageView): Arranged[] {
  const shared = page.body.components;
  const result: Arranged[] = [];
  for (const { key, hidden, where } of view?.body.components ?? []) {
    const component = shared.find((c) => c.key === key);
    if (component) result.push({ component, hidden, where });
  }
  shared.forEach((component, index) => {
    if (result.some((r) => r.component.key === component.key)) return;
    const before = result.findIndex(
      (r) => r.component.key === shared[index - 1]?.key,
    );
    result.splice(before + 1, 0, { component, hidden: false, where: [] });
  });
  return result;
}

export type ShownComponent = Component & { where?: Filter[] };
export const shownBlocks = (items: Arranged[]): ShownComponent[] =>
  withoutLoneRails(
    items
      .filter((item) => !item.hidden)
      .map(({ component, where }) => ({ ...component, where })),
  );

/** Blocks of one swipe strip are shown together, so they are listed and moved together. */
function groups(items: Arranged[]) {
  const result: Arranged[][] = [];
  for (const item of items) {
    const rail = item.component.rail;
    const strip = rail && result.find((g) => g[0].component.rail === rail);
    if (strip) strip.push(item);
    else result.push([item]);
  }
  return result;
}
export const together = (items: Arranged[]) => groups(items).flat();

/** Moves a block one visible step: inside its strip first, then past the whole neighbour. */
export function moved(items: Arranged[], key: string, step: -1 | 1) {
  const all = groups(items);
  const group = all.findIndex((g) => g.some((i) => i.component.key === key));
  const inside = all[group].findIndex((i) => i.component.key === key);
  const swap = <T>(list: T[], from: number) => {
    const next = [...list];
    [next[from], next[from + step]] = [next[from + step], next[from]];
    return next;
  };
  if (all[group][inside + step]) all[group] = swap(all[group], inside);
  else if (all[group + step]) return swap(all, group).flat();
  return all.flat();
}

/** What to save. Nothing personal left means going back to the shared page. */
export function arrangeOperation(page: Resource<PageDef>, items: Arranged[]) {
  const plain = together(arranged(page));
  const same = items.every(
    (item, index) =>
      !item.hidden &&
      !item.where.length &&
      item.component.key === plain[index]?.component.key,
  );
  return {
    op: "ui.arrange_page",
    key: page.key,
    components: same
      ? []
      : items.map(({ component, hidden, where }) => ({
          key: component.key,
          hidden,
          where,
        })),
  };
}
