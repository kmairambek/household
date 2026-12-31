import { apiFetch } from "./api";
export type AgentStage =
  | "waiting"
  | "planning"
  | "reading"
  | "committing"
  | "completed"
  | "failed"
  | "access_changed";
export async function watchAgent(
  key: string,
  signal: AbortSignal,
  onStage: (stage: AgentStage) => void,
) {
  try {
    const response = await apiFetch(
      `/agent/events?key=${encodeURIComponent(key)}`,
      {
        headers: { Accept: "text/event-stream" },
        signal,
      },
    );
    if (!response.ok || !response.body) return;
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    try {
      while (!signal.aborted) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder
          .decode(value, { stream: true })
          .replace(/\r\n/g, "\n");
        if (buffer.length > 65536) break;
        let index;
        while ((index = buffer.indexOf("\n\n")) >= 0) {
          const event = buffer.slice(0, index);
          buffer = buffer.slice(index + 2);
          const payload = event
            .split("\n")
            .filter((line) => line.startsWith("data:"))
            .map((line) => line.slice(5).trim())
            .join("\n");
          if (!payload) continue;
          try {
            const result = JSON.parse(payload);
            if (
              result.key === key &&
              [
                "waiting",
                "planning",
                "reading",
                "committing",
                "completed",
                "failed",
                "access_changed",
              ].includes(result.stage)
            )
              onStage(result.stage);
          } catch {
            /* A malformed status must not change the turn result. */
          }
        }
      }
    } finally {
      await reader.cancel().catch(() => {});
    }
  } catch {
    /* Turn POST remains authoritative if status streaming is unavailable. */
  }
}
