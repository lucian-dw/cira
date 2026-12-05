import { useEffect, useState } from "react";
import {
  ArrowRight,
  ArrowUp,
  ChevronRight,
  Eye,
  EyeOff,
  Folder,
  Home,
  LoaderCircle,
  Server,
} from "lucide-react";
import { api } from "../lib/api";
import { useWorkspaceLocation } from "../lib/useWorkspaceLocation";
import Select from "../components/ui/Select";

type FolderListing = {
  path: string;
  parent: string | null;
  roots: string[];
  directories: string[];
  host: string;
};

/** Browses the filesystem of the current Harness service, including headless servers. */
export default function FolderBrowser({
  initialPath = "",
  actionLabel = "选择此文件夹",
  onChoose,
  onCancel,
}: {
  initialPath?: string;
  actionLabel?: string;
  onChoose: (path: string) => void | Promise<void>;
  onCancel: () => void;
}) {
  const workspace = useWorkspaceLocation();
  const [location, setLocation] = useState({ path: initialPath });
  const [path, setPath] = useState(initialPath);
  const [hidden, setHidden] = useState(false);
  const [listing, setListing] = useState<FolderListing | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError("");
    const params = new URLSearchParams({ show_hidden: String(hidden) });
    if (location.path) params.set("path", location.path);
    api<FolderListing>(
      "/folders?" + params,
      "GET",
      undefined,
      controller.signal,
    )
      .then((value) => {
        setListing(value);
        setPath(value.path);
      })
      .catch((e) => {
        if (!controller.signal.aborted) setError(e.message);
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [location, hidden]);

  return (
    <div className="folder-browser" aria-busy={loading || busy}>
      <div className="folder-location">
        <Server size={16} />
        <strong>{workspace?.host || listing?.host || "当前工作台"}</strong>
        <span>项目文件夹</span>
      </div>
      <div className="folder-toolbar">
        <button
          type="button"
          className="icon-button"
          aria-label="上一级"
          disabled={!listing?.parent || loading || busy}
          onClick={() => setLocation({ path: listing!.parent! })}
        >
          <ArrowUp size={17} />
        </button>
        <button
          type="button"
          className="icon-button"
          aria-label="起始目录"
          disabled={busy}
          onClick={() => setLocation({ path: "" })}
        >
          <Home size={17} />
        </button>
        <input
          aria-label="文件夹路径"
          autoFocus
          value={path}
          placeholder="输入目录路径"
          disabled={busy}
          onChange={(e) => setPath(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              e.preventDefault();
              setLocation({ path: path.trim() });
            }
          }}
        />
        <button
          type="button"
          className="icon-button"
          aria-label="前往目录"
          disabled={busy}
          onClick={() => setLocation({ path: path.trim() })}
        >
          <ArrowRight size={17} />
        </button>
        <button
          type="button"
          className="icon-button"
          aria-label="显示隐藏文件夹"
          aria-pressed={hidden}
          disabled={busy}
          onClick={() => setHidden(!hidden)}
        >
          {hidden ? <Eye size={17} /> : <EyeOff size={17} />}
        </button>
      </div>
      {listing && listing.roots.length > 1 && (
        <Select
          aria-label="项目根目录"
          value={
            listing.roots.find(
              (root) =>
                listing.path === root ||
                listing.path
                  .replaceAll("\\", "/")
                  .startsWith(
                    root.replaceAll("\\", "/").replace(/\/$/, "") + "/",
                  ),
            ) ?? ""
          }
          onValueChange={(path) => setLocation({ path })}
          options={listing.roots.map((root) => ({ value: root, label: root }))}
        />
      )}
      <div className="folder-list" aria-label="文件夹列表">
        {loading ? (
          <div className="folder-empty" role="status">
            <LoaderCircle size={18} className="spinner" />
            正在读取目录…
          </div>
        ) : error ? (
          <div className="folder-empty">
            <p className="form-error" role="alert">
              {error}
            </p>
            <button type="button" onClick={() => setLocation({ path })}>
              重试
            </button>
          </div>
        ) : listing?.directories.length ? (
          listing.directories.map((name) => (
            <button
              type="button"
              className="folder-entry"
              key={name}
              disabled={busy}
              onClick={() =>
                setLocation({
                  path: listing.path.replace(/[/\\]$/, "") + "/" + name,
                })
              }
            >
              <Folder size={17} />
              <span>{name}</span>
              <ChevronRight size={15} />
            </button>
          ))
        ) : (
          <div className="folder-empty">
            <Folder size={22} />
            此目录下暂无子文件夹
          </div>
        )}
      </div>
      <footer className="form-footer">
        <button type="button" disabled={busy} onClick={onCancel}>
          取消
        </button>
        <button
          type="button"
          className="primary"
          disabled={
            !listing || loading || busy || !!error || path !== listing.path
          }
          onClick={async () => {
            setBusy(true);
            try {
              await onChoose(listing!.path);
            } catch (e) {
              setError(e instanceof Error ? e.message : String(e));
            } finally {
              setBusy(false);
            }
          }}
        >
          {busy && <LoaderCircle size={16} className="spinner" />}
          {actionLabel}
        </button>
      </footer>
    </div>
  );
}
