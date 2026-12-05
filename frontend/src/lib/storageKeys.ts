/**
 * Centralized localStorage key registry and safe JSON persistence helpers for CIRA.
 * Keeping every browser storage key in one module prevents namespace drift and
 * ensures corrupted storage entries never crash UI mounts.
 */
export const STORAGE_KEYS = {
  session: "cira.session",
  theme: "cira.theme",
  draft: (sid: string) => `cira.draft.${sid}`,
  removedAttachments: (sid: string) => `cira.attachments.removed.${sid}`,
  submission: (sid: string) => `cira.submission.${sid}`,
  submissionFeedback: (sid: string) => `cira.submission-feedback.${sid}`,
  quotes: (sid: string) => `cira.quotes.${sid}`,
  thinkingExpanded: (sid: string, turnId: string) => `cira.think.${sid}.${turnId}`,
  stepExpanded: (sid: string, intentId: string) => `cira.step.${sid}.${intentId}`,
  turnExpanded: (sid: string, turnId: string) => `cira.turn.${sid}.${turnId}`,
} as const;

export function readStorageJson<T>(
  storage: Pick<Storage, "getItem">,
  key: string,
  fallback: T,
): T {
  try {
    const raw = storage.getItem(key);
    if (!raw) return fallback;
    return JSON.parse(raw) as T;
  } catch {
    return fallback;
  }
}

export function writeStorageJson(
  storage: Pick<Storage, "setItem">,
  key: string,
  value: unknown,
): void {
  try {
    storage.setItem(key, JSON.stringify(value));
  } catch {
    /* Ignore quota / private-mode storage errors gracefully. */
  }
}
