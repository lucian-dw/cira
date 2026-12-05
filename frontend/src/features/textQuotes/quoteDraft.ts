import { useMemo, useSyncExternalStore } from "react";

export type TextQuote = { id: string; text: string; comment: string };

export function quoteInstruction(quotes: readonly TextQuote[], instruction: string): string {
  if (!quotes.length) return instruction;
  const excerpts = quotes.map((quote, index) => {
    const text = quote.text.replace(/\r\n?/g, "\n").split("\n").map(line => `> ${line}`).join("\n");
    return `引用 ${index + 1}：\n${text}${quote.comment.trim() ? `\n\n评论：${quote.comment}` : ""}`;
  });
  return [...excerpts, ...(instruction ? [instruction] : [])].join("\n\n");
}

function storage(): Storage | undefined {
  try { return window.localStorage; } catch { return undefined; }
}

/** Session-local browser draft. Sent messages contain ordinary quoted text only. */
class QuoteDraft {
  private items: TextQuote[];
  private listeners = new Set<() => void>();
  private key: string;
  revision = 0;

  constructor(sid: string) {
    this.key = "cira.quotes." + sid;
    try {
      const saved: unknown = JSON.parse(storage()?.getItem(this.key) ?? "[]");
      this.items = Array.isArray(saved) ? saved.filter((q): q is TextQuote =>
        q && typeof q.id === "string" && typeof q.text === "string" && q.text.trim()
        && typeof q.comment === "string") : [];
    } catch { this.items = []; }
  }

  snapshot = () => this.items;
  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => { this.listeners.delete(listener); };
  };
  private update(items: TextQuote[]) {
    this.items = items;
    this.revision++;
    // A full/unavailable browser store must not prevent editing or sending.
    try {
      if (items.length) storage()?.setItem(this.key, JSON.stringify(items));
      else storage()?.removeItem(this.key);
    } catch { /* Keep the current in-memory draft. */ }
    this.listeners.forEach(listener => listener());
  }
  add = (text: string, comment: string) => {
    if (text.trim()) this.update([...this.items, { id: crypto.randomUUID(), text, comment }]);
  };
  remove = (id: string) => this.update(this.items.filter(item => item.id !== id));
  clear = () => this.update([]);
}

export function useTextQuotes(sid: string) {
  const quoteDraft = useMemo(() => new QuoteDraft(sid), [sid]);
  const quotes = useSyncExternalStore(quoteDraft.subscribe, quoteDraft.snapshot);
  return { quotes, quoteDraft };
}
