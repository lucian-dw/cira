/**
 * Session snapshot and SSE stream controller.
 *
 * Ordering invariants:
 * - `snapshot.turns` MUST stay sorted `started DESC` (index 0 = newest turn).
 * - `snapshot.messages` MUST stay sorted `seq ASC` (oldest -> newest).
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError, type Snapshot, type EventEnvelope } from "./api";

function mergeRows<T>(old: T[], next: T[], key: (row: T) => unknown) {
  return [...new Map([...old, ...next].map((row) => [key(row), row])).values()];
}

function sortTurnsDesc<T extends { started: number }>(rows: T[]): T[] {
  return [...rows].sort((a, b) => b.started - a.started);
}

export function useSession(sid: string | null) {
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [events, setEvents] = useState<EventEnvelope[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [connected, setConnected] = useState(false);
  const refreshRef = useRef<() => Promise<void>>(async () => {});
  const olderRef = useRef<Json[]>([]);
  const olderTurns = useRef<Snapshot["turns"]>([]);
  const olderIntents = useRef<Snapshot["intents"]>([]);
  const active = useRef(sid);
  active.current = sid;
  type Json = Record<string, any>;
  useEffect(() => {
    setSnapshot(null);
    setEvents([]);
    setError(null);
    setConnected(false);
    olderRef.current = [];
    olderTurns.current = [];
    olderIntents.current = [];
    if (!sid) return;
    let closed = false,
      source: EventSource | null = null,
      loading = false,
      again = false,
      timer: ReturnType<typeof setTimeout> | null = null;
    let cursor = 0,
      authoritative = 0;
    let authoritativeLive = 0;
    let pending: EventEnvelope[] = [];
    const seen = new Set<string>();
    const controller = new AbortController();
    async function refresh(): Promise<boolean> {
      if (loading) {
        again = true;
        return true;
      }
      loading = true;
      let ok = false;
      try {
        do {
          again = false;
          const data = await api<Snapshot>(
            "/sessions/" + sid,
            "GET",
            undefined,
            controller.signal,
          );
          if (closed) return false;
          authoritative = data.cursor;
          authoritativeLive = data.live_cursor ?? 0;
          data.messages = mergeRows(
            olderRef.current,
            data.messages,
            (row) => row.seq,
          ).sort((a, b) => a.seq - b.seq);
          data.turns = sortTurnsDesc(
            mergeRows(olderTurns.current, data.turns, (row) => row.turn_id),
          );
          data.intents = mergeRows(
            olderIntents.current,
            data.intents,
            (row) => row.intent_id,
          );
          setSnapshot(data);
          setError(null);
          ok = true;
        } while (again && !closed);
      } catch (e) {
        if (!closed) setError(String(e));
        if (e instanceof ApiError && (e.status === 404 || e.status === 403)) {
          ok = false;
        }
      } finally {
        loading = false;
      }
      return ok;
    }
    refreshRef.current = async () => { await refresh(); };
    let openedOnce = false;
    const flush = () => {
      timer = null;
      const batch = pending.sort((a, b) => a.sequence - b.sequence);
      pending = [];
      setEvents((old) =>
        mergeRows(old, batch, (e) => e.event_id)
          .sort((a, b) => a.sequence - b.sequence)
          .slice(-2000),
      );
      const deltas = batch.filter(
        (e) =>
          e.kind === "turn.progress" &&
          e.occurred_at > authoritativeLive &&
          (e.ephemeral || e.sequence > authoritative),
      );
      if (deltas.length)
        setSnapshot(
          (old) =>
            old && {
              ...old,
              turns: old.turns.map((t) => ({
                ...t,
                partial_text: deltas
                  .filter((e) => e.turn_id === t.turn_id)
                  .sort((a, b) => a.occurred_at - b.occurred_at)
                  .reduce<string>(
                    (text, e) =>
                      String(
                        e.payload.text ??
                          (e.payload.seq === 1 ? "" : text) + String(e.payload.delta ?? ""),
                      ),
                    t.partial_text,
                  ),
              })),
            },
        );
      if (
        batch.some(
          (e) =>
            e.kind !== "turn.progress" && e.kind !== "tool_arguments_delta",
        )
      )
        void refresh();
    };
    void refresh().then((loaded) => {
      if (closed || !loaded) return;
      cursor = authoritative;
      source = new EventSource(
        `/api/sessions/${sid}/events?stream=1&after=${cursor}`,
      );
      source.onopen = () => {
        setConnected(true);
        // Initial snapshot was just fetched; only resync on subsequent reconnects.
        if (openedOnce) void refresh();
        openedOnce = true;
      };
      source.onerror = () => {
        if (!closed) setConnected(false);
      };
      source.onmessage = (message) => {
        let event: EventEnvelope;
        try {
          event = JSON.parse(message.data) as EventEnvelope;
        } catch {
          return;
        }
        if (!event.ephemeral) cursor = Math.max(cursor, event.sequence);
        if (seen.has(event.event_id)) return;
        seen.add(event.event_id);
        if (seen.size > 2000) seen.delete(seen.values().next().value!);
        if (!event.ephemeral && event.sequence < cursor) void refresh();
        pending.push(event);
        if (!timer) timer = setTimeout(flush, 60);
      };
    });
    const resume = () => { if (!closed) void refresh(); };
    window.addEventListener("online", resume);
    window.addEventListener("focus", resume);
    return () => {
      closed = true;
      controller.abort();
      source?.close();
      if (timer) clearTimeout(timer);
      window.removeEventListener("online", resume);
      window.removeEventListener("focus", resume);
    };
  }, [sid]);
  const refresh = useCallback(() => refreshRef.current(), []);
  const loadOlder = useCallback(async () => {
    if (!sid || !snapshot?.messages.length) return;
    const data = await api(
      "/sessions/" + sid + "/messages?before=" + snapshot.messages[0].seq,
    );
    if (active.current !== sid) return;
    olderRef.current = mergeRows(
      olderRef.current,
      data.messages,
      (row) => row.seq,
    );
    olderTurns.current = mergeRows(
      olderTurns.current,
      data.turns ?? [],
      (row) => row.turn_id,
    );
    olderIntents.current = mergeRows(
      olderIntents.current,
      data.intents ?? [],
      (row) => row.intent_id,
    );
    setSnapshot(
      (old) =>
        old && {
          ...old,
          messages: mergeRows(
            data.messages,
            old.messages,
            (row) => row.seq,
          ).sort((a, b) => a.seq - b.seq),
          turns: sortTurnsDesc(
            mergeRows(old.turns, data.turns ?? [], (row) => row.turn_id),
          ),
          intents: mergeRows(
            old.intents,
            data.intents ?? [],
            (row) => row.intent_id,
          ),
        },
    );
  }, [sid, snapshot?.messages]);
  const clearError = useCallback(() => setError(null), []);
  return { snapshot, events, error, clearError, connected, refresh, loadOlder };
}
