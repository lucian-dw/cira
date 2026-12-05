import { useState } from "react";
import { FilePenLine } from "lucide-react";
import type { FileChange } from "../../lib/api";

export default function TaskChanges({ changes, onOpen }: { changes: FileChange[]; onOpen: () => void }) {
  const [expanded, setExpanded] = useState(false);
  const added = changes.reduce((total, change) => total + change.add, 0);
  const deleted = changes.reduce((total, change) => total + change.delete, 0);
  return <section className="task-changes" aria-label="文件修改">
    <header>
      <FilePenLine size={16} aria-hidden="true" />
      <strong>已编辑 {changes.length} 个文件</strong>
      <span className="added">+{added}</span><span className="deleted">−{deleted}</span>
      <button className="text-link" onClick={onOpen}>查看变更</button>
    </header>
    <ul>{changes.slice(0, expanded ? undefined : 3).map(file =>
      <li key={file.path}><code>{file.path}</code><span className="added">+{file.add}</span><span className="deleted">−{file.delete}</span></li>
    )}</ul>
    {changes.length > 3 && <button className="text-link" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
      {expanded ? "收起" : `再显示 ${changes.length - 3} 个文件`}
    </button>}
  </section>;
}
