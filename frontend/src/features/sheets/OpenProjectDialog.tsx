import { useEffect, useRef, useState } from "react";
import { Folder } from "lucide-react";
import { api } from "../../lib/api";
import { useWorkspaceLocation } from "../../lib/useWorkspaceLocation";
import Select from "../../components/ui/Select";
import FolderBrowser from "../FolderBrowser";
import { Dialog } from "./Dialog";

export function OpenProject({
  executors,
  initialExecutor = "local",
  onClose,
  onOpen,
}: {
  executors: string[];
  initialExecutor?: string;
  onClose: () => void;
  onOpen: (sid: string) => void;
}) {
  const [executor, setExecutor] = useState(initialExecutor);
  const [path, setPath] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const started = useRef(false);
  const workspace = useWorkspaceLocation();
  const nativePicker =
    !!window.ciraNative?.chooseFolder && workspace?.mode !== "remote";

  async function open(targetPath: string, targetExecutor: string) {
    const project = await api("/projects/open", "POST", {
      root_uri: targetPath,
      executor_id: targetExecutor,
      trusted: true,
    });
    const session = await api(
      "/projects/" + project.id + "/sessions",
      "POST",
      {},
    );
    onOpen(session.id);
  }

  async function choose() {
    setBusy(true);
    setError("");
    try {
      const selected = await window.ciraNative!.chooseFolder();
      if (selected) await open(selected, "local");
      else onClose();
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }

  useEffect(() => {
    if (initialExecutor === "local" && nativePicker && !started.current) {
      started.current = true;
      void choose();
    }
  }, [nativePicker]);

  if (initialExecutor === "local") {
    if (!nativePicker)
      return (
        <Dialog title="打开项目" onClose={onClose}>
          <div className="sheet-body">
            <FolderBrowser
              actionLabel="打开项目"
              onChoose={(chosenPath) => open(chosenPath, "local")}
              onCancel={onClose}
            />
          </div>
        </Dialog>
      );
    if (!error) return null;
    return (
      <Dialog title="打开项目" onClose={onClose}>
        <div className="sheet-body form-stack">
          <p className="form-error" role="alert">
            {error}
          </p>
          <button
            className="primary"
            disabled={busy}
            onClick={() => void choose()}
          >
            <Folder size={16} />
            选择文件夹
          </button>
        </div>
      </Dialog>
    );
  }

  return (
    <Dialog title="打开服务器项目" onClose={onClose}>
      <form
        className="sheet-body form-stack"
        onSubmit={async (e) => {
          e.preventDefault();
          setBusy(true);
          setError("");
          try {
            await open(path, executor);
          } catch (e) {
            setError(String(e));
          } finally {
            setBusy(false);
          }
        }}
      >
        <label>
          服务器
          <Select
            aria-label="服务器"
            value={executor}
            onValueChange={setExecutor}
            options={executors
              .filter((value) => value !== "local")
              .map((value) => ({ value, label: value }))}
          />
        </label>
        <label>
          项目文件夹
          <input
            value={path}
            onChange={(e) => setPath(e.target.value)}
            placeholder="/home/user/project"
            autoFocus
            required
          />
        </label>
        {error && (
          <p className="form-error" role="alert">
            {error}
          </p>
        )}
        <footer className="form-footer">
          <button className="primary" disabled={!path.trim() || busy}>
            {busy ? "正在打开…" : "打开项目"}
          </button>
        </footer>
      </form>
    </Dialog>
  );
}
