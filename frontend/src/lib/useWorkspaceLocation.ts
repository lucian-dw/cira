import { useEffect, useState } from "react";

/** Display-only desktop context; remote pages receive no local credentials or commands. */
export type WorkspaceLocation = {
  mode: "local" | "remote" | "server";
  host: string;
};

/** Strip transport prefixes (`ssh:`/`remote:`) and ignore `local` to produce a clean host badge. */
export function cleanRemoteHost(raw?: string | null): string | undefined {
  const stripped = (raw ?? "").trim().replace(/^(?:ssh|remote):/i, "").trim();
  if (!stripped || stripped.toLowerCase() === "local") return undefined;
  return stripped;
}

export function useWorkspaceLocation() {
  const [workspace, setWorkspace] = useState(window.ciraWorkspace);
  useEffect(() => {
    const refresh = () => setWorkspace(window.ciraWorkspace);
    window.addEventListener("cira-native-ready", refresh);
    refresh();
    return () => window.removeEventListener("cira-native-ready", refresh);
  }, []);
  return workspace;
}
