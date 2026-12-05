import { useEffect, useMemo, useSyncExternalStore } from "react";
import type { Json } from "../../lib/api";
import { sameTurnPayload, type PendingSubmission } from "../../lib/turnSubmission";
import type { TextQuote } from "../textQuotes/quoteDraft";

export interface SubmissionFeedback {
  payload: PendingSubmission;
  draft: string;
  quotes: TextQuote[];
  attachments: Json[];
  status: "sending" | "unknown" | "accepted";
  error?: string;
}
const eventName = "cira:submission-feedback";

/** Presentation is separate from the durable transport record. No subscription
 * or reload retries a write; only an explicit user action can do that. */
export class FeedbackStore {
  private raw: string | null | undefined;
  private pendingRaw: string | null = null;
  private value: SubmissionFeedback | null = null;
  private key: string;
  constructor(private sid: string) {
    this.key = "cira.submission-feedback." + sid;
    const saved = this.snapshot();
    if (saved?.status === "sending") this.save({ ...saved, status: "unknown" });
  }
  snapshot = (): SubmissionFeedback | null => {
    const raw = localStorage.getItem(this.key);
    const pending = localStorage.getItem("cira.submission." + this.sid);
    if (raw !== this.raw || pending !== this.pendingRaw) {
      this.pendingRaw = pending;
      this.raw = raw;
      try { this.value = raw ? JSON.parse(raw) : null; } catch { this.value = null; }
    }
    // Upgrade an unresolved operation from older clients without consuming the current draft.
    if (!this.value) {
      if (pending) {
        try {
          this.value = { payload: JSON.parse(pending), draft: "", quotes: [], attachments: [], status: "unknown" };
        } catch { /* A corrupt transport record is reported by the send path. */ }
      }
    }
    return this.value;
  };
  save(value: SubmissionFeedback | null) {
    // Persist first: if storage fails, the composer must keep the original draft.
    if (value) localStorage.setItem(this.key, JSON.stringify(value));
    else localStorage.removeItem(this.key);
    this.raw = value ? JSON.stringify(value) : null;
    this.value = value;
    window.dispatchEvent(new CustomEvent(eventName));
  }
  subscribe = (notify: () => void) => {
    const update = () => { notify(); };
    window.addEventListener(eventName, update);
    window.addEventListener("storage", update);
    return () => {
      window.removeEventListener(eventName, update);
      window.removeEventListener("storage", update);
    };
  };
}
const stores = new Map<string, FeedbackStore>();
export function useSubmissionFeedback(sid: string, submissions: Json[] = []) {
  const store = useMemo(() => {
    let store = stores.get(sid);
    if (!store) { store = new FeedbackStore(sid); stores.set(sid, store); }
    return store;
  }, [sid]);
  const feedback = useSyncExternalStore(store.subscribe, store.snapshot);
  useEffect(() => {
    if (!feedback) return;
    const receipt = submissions.find(item => item.request_id === feedback.payload.request_id
      && item.durable && sameTurnPayload(item as PendingSubmission, feedback.payload));
    if (!receipt) return;
    const key = "cira.submission." + sid;
    const pending = localStorage.getItem(key);
    if (pending && JSON.parse(pending).request_id === receipt.request_id) localStorage.removeItem(key);
    store.save(null);
  }, [feedback, submissions, sid, store]);
  return { feedback, feedbackStore: store };
}
