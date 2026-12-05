import {
  AlertTriangle,
  CircleX,
  CornerDownLeft,
  LoaderCircle,
  Paperclip,
  X,
} from "lucide-react";
import type { Json } from "../../lib/api";
import { SlimReturnIcon } from "./composerMeta";

export type SteerQueueBarProps = {
  pendingSteer: Json | null;
  turning: boolean;
  pendingStatus: string;
  canPromoteSteer: boolean;
  canWithdrawSteer: boolean;
  promotingId: string | null;
  withdrawingId: string | null;
  onPromote: (steer: Json) => void;
  onWithdraw: (steer: Json) => void;
  rejectedDraft: string | null;
  hasPayload: boolean;
  onRestoreRejected: () => void;
  onDismissRejected: () => void;
  expiredSteer: Json | null;
  onRestoreExpired: (steer: Json) => void;
  onDismissExpired: (requestId: string) => void;
};

export function SteerQueueBar({
  pendingSteer,
  turning,
  pendingStatus,
  canPromoteSteer,
  canWithdrawSteer,
  promotingId,
  withdrawingId,
  onPromote,
  onWithdraw,
  rejectedDraft,
  hasPayload,
  onRestoreRejected,
  onDismissRejected,
  expiredSteer,
  onRestoreExpired,
  onDismissExpired,
}: SteerQueueBarProps) {
  return (
    <>
      {pendingSteer && (
        <div
          className="composer-pending-bar composer-steer-bubble"
          role="group"
          aria-label="待接手纠偏"
        >
          <span className="composer-steer-indicator" title={pendingStatus}>
            {turning ? (
              <LoaderCircle size={13} className="spinner" aria-hidden="true" />
            ) : (
              <span className="composer-steer-dot" aria-hidden="true" />
            )}
            <span className="sr-only" role="status">
              {pendingStatus}
            </span>
          </span>
          {pendingSteer.instruction && (
            <span
              className="composer-steer-preview"
              title={pendingSteer.instruction}
            >
              {pendingSteer.instruction}
            </span>
          )}
          {pendingSteer.attachment_ids?.length > 0 && (
            <span
              className="composer-steer-attach"
              title={`${pendingSteer.attachment_ids.length} 个附件`}
            >
              <Paperclip size={12} aria-hidden="true" />
              <span>{pendingSteer.attachment_ids.length}</span>
            </span>
          )}
          <div className="composer-steer-actions">
            {canPromoteSteer && (
              <button
                type="button"
                className="icon-button subtle-btn composer-steer-btn is-promote"
                aria-label="立即转向"
                title="立即转向"
                disabled={
                  promotingId === pendingSteer.request_id ||
                  withdrawingId === pendingSteer.request_id
                }
                onClick={() => onPromote(pendingSteer)}
              >
                <SlimReturnIcon />
              </button>
            )}
            {canWithdrawSteer && (
              <button
                type="button"
                className="icon-button subtle-btn composer-steer-btn is-withdraw"
                aria-label="撤回"
                title="撤回"
                disabled={
                  withdrawingId === pendingSteer.request_id ||
                  promotingId === pendingSteer.request_id
                }
                onClick={() => onWithdraw(pendingSteer)}
              >
                <CircleX size={15} strokeWidth={1.75} aria-hidden="true" />
              </button>
            )}
          </div>
        </div>
      )}
      {rejectedDraft && (
        <div
          className="composer-pending-bar composer-steer-bubble"
          role="group"
          aria-label="未送达的消息"
        >
          <AlertTriangle size={14} aria-hidden="true" />
          <span className="composer-steer-preview" title={rejectedDraft}>
            {rejectedDraft}
          </span>
          <button
            type="button"
            className="icon-button subtle-btn"
            aria-label="放回输入框"
            title="放回输入框"
            disabled={hasPayload}
            onClick={onRestoreRejected}
          >
            <CornerDownLeft size={15} aria-hidden="true" />
          </button>
          <button
            type="button"
            className="icon-button subtle-btn"
            aria-label="关闭提示"
            title="关闭提示"
            onClick={onDismissRejected}
          >
            <X size={14} aria-hidden="true" />
          </button>
        </div>
      )}
      {expiredSteer && !pendingSteer && (
        <div
          className="composer-pending-bar"
          role="status"
          aria-label="上次未送达的纠偏"
        >
          <div className="composer-pending-copy">
            <AlertTriangle size={14} aria-hidden="true" />
            <span>
              上次未送达：{expiredSteer.instruction || "附件消息"}
            </span>
          </div>
          <div className="composer-steer-actions">
            <button
              type="button"
              className="composer-pending-locate"
              disabled={hasPayload}
              title={hasPayload ? "请先清空或保留当前草稿" : "放回输入框以便重发"}
              onClick={() => onRestoreExpired(expiredSteer)}
            >
              放入输入框
            </button>
            <button
              type="button"
              className="icon-button subtle-btn"
              aria-label="忽略未送达提示"
              onClick={() => onDismissExpired(expiredSteer.request_id)}
            >
              <X size={12} aria-hidden="true" />
            </button>
          </div>
        </div>
      )}
    </>
  );
}
