export type SubmissionMode = "auto" | "steer" | "interrupt";
export interface TurnPayload {
  instruction: string;
  resume: boolean;
  attachment_ids: string[];
  mode?: SubmissionMode;
  expected_task_id?: string | null;
  expected_turn_id?: string | null;
  expected_approval_id?: string | null;
}
export type PendingSubmission = TurnPayload & { request_id: string };
type Transport = (path: string, method?: string, body?: PendingSubmission) => Promise<any>;
export interface SubmissionResult {
  receipt: { durable: boolean; request_id: string; error?: string };
  payload: PendingSubmission;
  // True means this click resolved an earlier operation, not the current draft.
  recovered: boolean;
}

const flights = new WeakMap<Storage, Map<string, Promise<SubmissionResult>>>();

export function sameTurnPayload(left: TurnPayload, right: TurnPayload): boolean {
  return left.instruction === right.instruction && left.resume === right.resume &&
    (left.mode ?? "auto") === (right.mode ?? "auto") &&
    (left.expected_task_id ?? null) === (right.expected_task_id ?? null) &&
    (left.expected_turn_id ?? null) === (right.expected_turn_id ?? null) &&
    (left.expected_approval_id ?? null) === (right.expected_approval_id ?? null) &&
    Array.isArray(left.attachment_ids) && Array.isArray(right.attachment_ids) &&
    left.attachment_ids.length === right.attachment_ids.length &&
    left.attachment_ids.every((id, index) => id === right.attachment_ids[index]);
}

/** Only explicit submission calls can retry a write. Unknown outcomes retain their
 * original identity and immutable payload, even when a concurrent GET sees nothing.
 */
export function submitDurably(
  sid: string, payload: TurnPayload, transport: Transport, storage: Storage,
  identity: () => string,
): Promise<SubmissionResult> {
  let sessions = flights.get(storage);
  if (!sessions) { sessions = new Map(); flights.set(storage, sessions); }
  const running = sessions.get(sid);
  if (running) return running;
  const operation = submit().finally(() => sessions!.delete(sid));
  sessions.set(sid, operation);
  return operation;

  async function submit(): Promise<SubmissionResult> {
    const key = "cira.submission." + sid;
    const previous = storage.getItem(key);
    const pending: PendingSubmission = previous ? JSON.parse(previous) : {
      ...payload, attachment_ids: [...payload.attachment_ids], request_id: identity(),
    };
    // Persist before network I/O. Never overwrite an unresolved operation with edits.
    if (!previous) storage.setItem(key, JSON.stringify(pending));
    let receipt;
    if (previous) {
      const found = await transport(`/sessions/${sid}/submissions/${pending.request_id}`, "GET");
      receipt = found?.submission;
    }
    if (!receipt) receipt = await transport(`/sessions/${sid}/turns`, "POST", pending);
    if (!receipt?.durable || receipt.request_id !== pending.request_id || !sameTurnPayload(receipt, pending))
      throw new Error("未收到匹配的持久化接收回执，原请求已保留；再次点击发送将先核对记录");
    // Do not erase a different pending record written by another tab.
    if (storage.getItem(key) === JSON.stringify(pending)) storage.removeItem(key);
    return { receipt, payload: pending, recovered: previous !== null };
  }
}
