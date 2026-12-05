import { useEffect, useRef, useState } from "react";
import { MoreHorizontal } from "lucide-react";
import { api } from "../../lib/api";
import { Dialog } from "../Sheets";
import type { Dataset } from "./types";

type Action = "rename" | "archive" | "restore";
type References = { drafts: number; workflows: number };

export default function DatasetActions({ dataset, onChange }: {
  dataset: Dataset;
  onChange: (dataset: Dataset) => void;
}) {
  const menu = useRef<HTMLDetailsElement>(null);
  const [action, setAction] = useState<Action | null>(null);
  const [name, setName] = useState(dataset.name);
  const [references, setReferences] = useState<References | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const path = `/data-assets/${encodeURIComponent(dataset.id)}`;
  const scope = `?project_id=${encodeURIComponent(dataset.project_id)}`;

  useEffect(() => {
    if (action !== "archive") return;
    const request = new AbortController();
    void api<References>(path + "/references" + scope, "GET", undefined, request.signal).then(
      result => { if (!request.signal.aborted) setReferences(result); },
      reason => { if (!request.signal.aborted) setError(`无法读取引用数量：${reason.message ?? reason}`); },
    );
    return () => request.abort();
  }, [action, path, scope]);

  function open(next: Action) {
    if (menu.current) menu.current.open = false;
    setName(dataset.name);
    setError("");
    setReferences(null);
    setAction(next);
  }

  async function save(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!action || busy || (action === "rename" && !name.trim())) return;
    setBusy(true);
    setError("");
    try {
      const change = action === "rename" ? { name: name.trim() } : { archived: action === "archive" };
      const updated = await api<Dataset>(path + scope, "PATCH", { ...change, revision: dataset.revision });
      setAction(null);
      onChange(updated);
    } catch (reason) {
      setError(String(reason));
    } finally {
      setBusy(false);
    }
  }

  const title = action === "rename" ? "重命名数据集" : action === "archive" ? "移出看板" : "恢复到看板";
  return <>
    <details className="dataset-actions" ref={menu} onBlur={event => {
      if (!event.currentTarget.contains(event.relatedTarget)) event.currentTarget.open = false;
    }} onKeyDown={event => {
      if (event.key === "Escape" && event.currentTarget.open) {
        event.preventDefault();
        event.stopPropagation();
        event.currentTarget.open = false;
        event.currentTarget.querySelector("summary")?.focus();
      }
    }}>
      <summary className="dataset-refresh-btn" aria-label="数据集操作" title="数据集操作">
        <MoreHorizontal size={17} aria-hidden="true" />
      </summary>
      <div className="dataset-action-list">
        <button type="button" onClick={() => open("rename")}>重命名</button>
        {dataset.archived
          ? <button type="button" onClick={() => open("restore")}>恢复到看板</button>
          : <button type="button" onClick={() => open("archive")}>移出看板</button>}
      </div>
    </details>
    {action && (
      <Dialog title={title} onClose={() => { if (!busy) setAction(null); }}>
        <form className="sheet-body form-stack" onSubmit={save}>
          {action === "rename" ? (
            <label>数据集名称
              <input value={name} maxLength={120} required autoFocus onChange={event => setName(event.target.value)} />
            </label>
          ) : (
            <>
              <p>「{dataset.name}」</p>
              {action === "archive" ? <>
                <p>归档后可在「已归档」中恢复。原文件和已有实验引用会保留。</p>
                <p role="status">{references
                  ? `当前关联 ${references.drafts} 份草案、${references.workflows} 个已确认的实验。`
                  : error ? "引用数量暂不可用。" : "正在核对引用…"}</p>
              </> : <p>恢复后可在看板和实验配置中重新选择这份数据集。</p>}
            </>
          )}
          {error && <p className="form-error" role="alert">{error}</p>}
          <footer className="form-footer">
            <button type="button" disabled={busy} onClick={() => setAction(null)}>取消</button>
            <button type="submit" className="primary" disabled={busy || (action === "rename" && !name.trim())}>
              {busy ? "正在保存…" : action === "rename" ? "保存" : title}
            </button>
          </footer>
        </form>
      </Dialog>
    )}
  </>;
}
