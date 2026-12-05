import { useState } from "react";
import type { SubmissionFeedback } from "./state";
import "./submissionFeedback.css";

export default function RecoveryCard({ feedback, busy, hasDraft, onRetry, onEdit }: {
  feedback: SubmissionFeedback;
  busy: boolean;
  hasDraft: boolean;
  onRetry: () => void;
  onEdit: (text: string) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [copy, setCopy] = useState(feedback.payload.instruction);
  return <section className="submission-recovery" aria-label="待核对的消息">
    <strong>接收状态待确认</strong>
    <p>原消息已保留。请核对接收状态后再发送下一条。</p>
    <details><summary>查看原消息{feedback.payload.attachment_ids.length ? ` · ${feedback.payload.attachment_ids.length} 个附件` : ""}</summary>
      <pre>{feedback.payload.instruction || "继续当前任务"}</pre>
      {feedback.attachments.map(item => <div key={item.attachment_id}>{item.name}</div>)}
    </details>
    {feedback.error && <small>{feedback.error}</small>}
    <div className="submission-recovery-actions">
      <button type="button" disabled={busy} onClick={() => setEditing(!editing)}>编辑</button>
      <button type="button" disabled={busy} onClick={onRetry}>{busy ? "正在核对…" : "核对并重试"}</button>
    </div>
    {editing && <div>
      <textarea aria-label="编辑消息副本" value={copy} onChange={event => setCopy(event.target.value)} />
      <p>这里编辑的是副本；核对时仍使用原消息。{hasDraft ? "输入框已有新草稿，请先保留或清空它。" : ""}</p>
      <button type="button" disabled={hasDraft || busy} onClick={() => { onEdit(copy); setEditing(false); }}>放入输入框</button>
    </div>}
  </section>;
}
