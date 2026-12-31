import { api } from "./api";
import { clearQueuedLogout, logoutPending } from "./offline";
let work: Promise<void> | null = null;
export async function flushQueuedLogout() {
  if (!logoutPending()) return false;
  if (navigator.onLine === false) return true;
  if (!work)
    work = api("/auth/logout", {})
      .then(() => {
        clearQueuedLogout();
      })
      .finally(() => {
        work = null;
      });
  await work;
  return true;
}
