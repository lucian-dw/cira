/// <reference types="vite/client" />
interface Window {
  ciraWorkspace?: import("./lib/useWorkspaceLocation").WorkspaceLocation;
  ciraNative?: {
    chooseFolder: () => Promise<string | null>;
    openConnection?: () => Promise<void>;
    connection?: import("./lib/nativeConnection").NativeConnection;
  };
}
