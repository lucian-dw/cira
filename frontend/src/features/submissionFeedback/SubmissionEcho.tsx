import { CopyButton } from "../../lib/Markdown";
import type { Json } from "../../lib/api";
import type { SubmissionFeedback } from "./state";
import "./submissionFeedback.css";

export default function SubmissionEcho({ feedback, submissions }: {
  feedback: SubmissionFeedback | null;
  submissions: Json[];
}) {
  if (!feedback || feedback.status === "unknown" || submissions.some(item => item.request_id === feedback.payload.request_id)) return null;
  const mode = feedback.payload.mode ?? "auto";
  const hasApproval = Boolean(feedback.payload.expected_approval_id);
  const statusText =
    feedback.status === "sending"
      ? hasApproval
        ? "正在拒绝并转向…"
        : mode === "steer"
          ? "正在排队…"
          : mode === "interrupt"
            ? "正在立即转向…"
            : "正在发送…"
      : hasApproval
        ? "已提交转向"
        : mode === "steer"
          ? "已排队"
          : mode === "interrupt"
            ? "已请求立即转向"
            : "已发送";
  return <section className="conversation-turn" aria-label="本地发送消息">
    <div className="user-message-row">
      {feedback.status === "accepted" && feedback.payload.instruction.trim() && (
        <CopyButton text={feedback.payload.instruction} label="复制消息" className="user-message-copy" />
      )}
      <div className="user-bubble">
        <p data-quote-source="true">{feedback.payload.instruction || "继续当前任务"}</p>
        {feedback.attachments.map(item => <div key={item.attachment_id}>{item.name}</div>)}
      </div>
    </div>
    <div className="submission-echo-status" role="status">{statusText}</div>
  </section>;
}
