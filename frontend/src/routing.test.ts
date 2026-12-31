import { expect, it } from "vitest";
import { parseRoute, routePath } from "./routing";
it("round trips household, space, and record deep links", () => {
  for (const view of [
    "home",
    "data",
    "search",
    "page:reading_list",
    "record:r_123",
  ]) {
    const path = routePath("household-1", view);
    expect(parseRoute(path)).toEqual({
      householdId: "household-1",
      view,
      path,
    });
  }
});
it("keeps an inaccessible household identifier for server membership validation", () => {
  expect(parseRoute("/h/not-a-member/record/private").householdId).toBe(
    "not-a-member",
  );
  expect(parseRoute("/h/household-1/unknown").view).toBe("home");
  expect(parseRoute("/h/%broken/space/books").householdId).toBeNull();
});
