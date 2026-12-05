import type { Snapshot } from "./api";

/** A running experiment is independent of a model turn. Do not lock the composer
 * merely because its durable scientific workflow is still producing results. */
export function composerState(
  snapshot: Pick<Snapshot, "turns" | "approvals" | "session"> & { steering?: Snapshot["steering"] },
) {
  const stopping = snapshot.session?.status === "stopping";
  const replying = snapshot.turns.some((turn) => !turn.finish_reason);
  const awaitingApproval =
    snapshot.turns.some((turn) => turn.finish_reason === "waiting_approval") ||
    snapshot.approvals.some(
      (approval) =>
        approval.status === "awaiting_user" ||
        (!replying && ["awaiting_review", "approved"].includes(approval.status)),
    );
  const canSubmit = !replying && !awaitingApproval && !stopping;
  const actions = snapshot.steering?.actions ?? [];
  const pendingSteer = snapshot.steering?.pending ?? null;
  const canSteer =
    !stopping &&
    !awaitingApproval &&
    replying &&
    actions.includes("steer") &&
    Boolean(snapshot.steering?.task_id && snapshot.steering?.turn_id);
  const canInterrupt =
    !stopping &&
    !awaitingApproval &&
    replying &&
    actions.includes("interrupt") &&
    Boolean(snapshot.steering?.task_id && snapshot.steering?.turn_id);
  const canWithdrawSteer = Boolean(pendingSteer && actions.includes("withdraw"));
  const canPromoteSteer = Boolean(
    pendingSteer && pendingSteer.status === "queued_steer" && actions.includes("promote"),
  );
  const canRejectAndSteer = Boolean(
    !stopping &&
      awaitingApproval &&
      actions.includes("reject_and_steer") &&
      snapshot.steering?.task_id &&
      snapshot.steering?.turn_id &&
      snapshot.steering?.approval_id,
  );
  const rejectApprovalId = canRejectAndSteer ? (snapshot.steering?.approval_id ?? null) : null;
  const latestTurn = snapshot.turns.reduce<Snapshot["turns"][number] | undefined>(
    (best, turn) => (!best || turn.started > best.started ? turn : best),
    undefined,
  );
  return {
    stopping,
    replying,
    awaitingApproval,
    canSubmit,
    canSteer,
    canInterrupt,
    canWithdrawSteer,
    canPromoteSteer,
    canRejectAndSteer,
    rejectApprovalId,
    pendingSteer,
    canResume: canSubmit && ["step_limit", "deadline", "interrupted", "cancelled", "model_error", "tool_error", "runtime_error", "context_limit"]
      .includes(latestTurn?.finish_reason ?? ""),
    canStopReply: replying || awaitingApproval || stopping ||
      ["waiting_for_command", "waiting_for_ssh"].includes(latestTurn?.finish_reason ?? ""),
  };
}
