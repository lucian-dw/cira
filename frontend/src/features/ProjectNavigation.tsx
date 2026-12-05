import { useCallback, useState } from "react";
import {
  Archive,
  ArchiveRestore,
  Folder,
  FolderOpen,
  MoreHorizontal,
  Link2,
  Pin,
  PinOff,
  SearchX,
  Server,
  Settings2,
  SquarePen,
  Trash2,
  X,
  MessageSquare,
} from "lucide-react";
import { api, type Project, type Session } from "../lib/api";
import { copyText } from "../lib/Markdown";
import type { Detail } from "./Conversation";
import { Dialog, ProjectSettings } from "./Sheets";
import Menu, { type MenuPoint } from "./Menu";
import FolderBrowser from "./FolderBrowser";
import { useWorkspaceLocation } from "../lib/useWorkspaceLocation";

type NavigationMenu = { point: MenuPoint } & (
  { kind: "project"; project: Project } | { kind: "session"; session: Session }
);
type Removal =
  { kind: "project"; project: Project } | { kind: "session"; session: Session };

function normalizeRemoteHost(value?: string | null): string {
  const raw = (value ?? "").trim();
  if (!raw || raw.toLowerCase() === "local") return "";
  const stripped = raw.replace(/^(?:ssh|remote):/i, "").trim();
  if (!stripped || stripped.toLowerCase() === "local") return "";
  return stripped;
}

export type ProjectNavigationProps = {
  projects: Project[];
  byProject: Record<string, Session[]>;
  query: string;
  sid: string | null;
  archived: boolean;
  onSelect: (sid: string | null) => void;
  onCreate: (pid: string) => void;
  onDetail: (detail: Detail) => void;
  onChange: (refreshActive?: boolean) => void;
  onError: (error: string) => void;
  /** Optional toggle between active and archived session lists. */
  onToggleArchived?: () => void;
  /** Optional callback to clear the sidebar search query. */
  onClearQuery?: () => void;
  /** Optional remote workbench host label (e.g. `"im2"`). */
  workspaceHost?: string;
};

export default function ProjectNavigation({
  projects,
  byProject,
  query,
  sid,
  archived,
  onSelect,
  onCreate,
  onDetail,
  onChange,
  onError,
  onToggleArchived,
  onClearQuery,
  workspaceHost,
}: ProjectNavigationProps) {
  const [collapsed, setCollapsed] = useState<Record<string, boolean>>({
    legacy: true,
  });
  const [menu, setMenu] = useState<NavigationMenu | null>(null);
  const [editor, setEditor] = useState<Project | null>(null);
  const [removal, setRemoval] = useState<Removal | null>(null);
  const [removing, setRemoving] = useState(false);
  const [folder, setFolder] = useState<string | null>(null);
  const workspace = useWorkspaceLocation();
  const nativeFolders = !!window.ciraNative?.chooseFolder && workspace?.mode !== "remote";
  const closeMenu = useCallback(() => setMenu(null), []);
  async function run(action: () => Promise<unknown>, clear = false) {
    closeMenu();
    try {
      await action();
      if (clear) onSelect(null);
      onChange(!clear);
    } catch (e) {
      onError(String(e));
    }
  }
  const sessionChange = (s: Session, change: Record<string, unknown>) =>
    run(
      () => api("/sessions/" + s.id, "PATCH", change),
      "archived" in change && sid === s.id,
    );
  const edit = (p: Project) => {
    closeMenu();
    setEditor(p);
  };
  const askRemove = (value: Removal) => {
    closeMenu();
    setRemoval(value);
  };
  const rename = (s: Session) => {
    closeMenu();
    onDetail({ title: "重命名聊天", kind: "rename", data: s });
  };
  async function copySessionLink(session: Session) {
    const url = new URL(window.location.pathname, window.location.origin);
    url.hash = "session/" + encodeURIComponent(session.id);
    try {
      await copyText(url.href);
      closeMenu();
    } catch (error) {
      onError(String(error));
    }
  }
  const pinIcon = (pinned: boolean | undefined) =>
    pinned ? <PinOff size={15} /> : <Pin size={15} />;
  const projectSelected = (id: string) =>
    (byProject[id] ?? []).some((s) => s.id === sid);

  const trimmedQuery = query.trim();
  const loweredQuery = trimmedQuery.toLocaleLowerCase();
  const resolvedRemoteHost =
    workspace?.mode === "remote"
      ? normalizeRemoteHost(workspaceHost || workspace.host)
      : normalizeRemoteHost(workspaceHost);

  const visibleProjects = projects
    .filter((p) => {
      if (!archived) return !p.archived;
      const items = byProject[p.id] ?? [];
      return Boolean(p.archived || items.length > 0);
    })
    .map((project) => {
      const items = byProject[project.id] ?? [];
      const matches = loweredQuery
        ? items.filter((s) =>
            s.title.toLocaleLowerCase().includes(loweredQuery),
          )
        : items;
      if (
        loweredQuery &&
        !project.name.toLocaleLowerCase().includes(loweredQuery) &&
        !matches.length
      ) {
        return null;
      }
      return { project, items, matches };
    })
    .filter(
      (
        entry,
      ): entry is { project: Project; items: Session[]; matches: Session[] } =>
        entry !== null,
    );

  return (
    <>
      {archived && (
        <div className="archive-mode-banner" role="status">
          <Archive size={12} aria-hidden="true" />
          <span>归档会话</span>
          {onToggleArchived && (
            <button
              type="button"
              className="archive-return-btn"
              onClick={onToggleArchived}
            >
              返回
            </button>
          )}
        </div>
      )}

      <div className="project-tree">
        {visibleProjects.map(({ project, items, matches }) => {
          const expanded = !!trimmedQuery || !collapsed[project.id];
          const projectHost =
            normalizeRemoteHost(project.executor_id) || resolvedRemoteHost;
          return (
            <section className="project-group" key={project.id}>
              <div
                className={
                  "project-row " +
                  (menu?.kind === "project" && menu.project.id === project.id
                    ? "menu-open"
                    : "")
                }
                onContextMenu={(e) => {
                  e.preventDefault();
                  setMenu({
                    kind: "project",
                    project,
                    point: { x: e.clientX, y: e.clientY },
                  });
                }}
              >
                <button
                  className="project-title"
                  title={`${projectHost ? `远程 · ${projectHost}` : "本地"} · ${project.root_uri}`}
                  aria-expanded={expanded}
                  onClick={() =>
                    setCollapsed((old) => ({
                      ...old,
                      [project.id]: !old[project.id],
                    }))
                  }
                >
                  {expanded ? (
                    <FolderOpen size={15} className="folder-icon open" />
                  ) : (
                    <Folder size={15} className="folder-icon" />
                  )}
                  <span className="project-name-text">{project.name}</span>
                  {projectHost && (
                    <span
                      className="project-host-pill"
                      title={`远程工作台 · ${projectHost}`}
                    >
                      <Server size={10} aria-hidden="true" />
                      <span>{projectHost}</span>
                    </span>
                  )}
                  {project.pinned && (
                    <Pin size={10} className="pinned-mark" />
                  )}
                </button>
                  <div className="row-actions">
                    <button
                      className="icon-button"
                      aria-label={"项目操作 " + project.name}
                      aria-haspopup="menu"
                      aria-expanded={
                        menu?.kind === "project" &&
                        menu.project.id === project.id
                      }
                      onClick={(e) => {
                        if (
                          menu?.kind === "project" &&
                          menu.project.id === project.id
                        ) {
                          closeMenu();
                          return;
                        }
                        const rect = e.currentTarget.getBoundingClientRect();
                        setMenu({
                          kind: "project",
                          project,
                          point: { x: rect.left, y: rect.bottom + 5 },
                        });
                      }}
                    >
                      <MoreHorizontal size={15} />
                    </button>
                    {!archived && (
                      <button
                        className="icon-button"
                        title="新建会话"
                        aria-label={"新建会话 " + project.name}
                        onClick={() => {
                          if (trimmedQuery) onClearQuery?.();
                          onCreate(project.id);
                        }}
                      >
                        <SquarePen size={14} />
                      </button>
                    )}
                  </div>
                </div>
                <div
                  className={"collapse-wrapper " + (expanded ? "open" : "")}
                  inert={!expanded}
                >
                  <div className="collapse-inner">
                    <div className="session-tree">
                      {(trimmedQuery ? (matches.length ? matches : items) : items).map((session) => (
                        <div
                          key={session.id}
                          className={
                            "session-row " +
                            (session.id === sid ? "selected " : "") +
                            (menu?.kind === "session" &&
                            menu.session.id === session.id
                              ? "menu-open"
                              : "")
                          }
                          onContextMenu={(e) => {
                            e.preventDefault();
                            setMenu({
                              kind: "session",
                              session,
                              point: { x: e.clientX, y: e.clientY },
                            });
                          }}
                        >
                          <button
                            className="session-title"
                            title={session.title}
                            onClick={() => onSelect(session.id)}
                            onKeyDown={(e) => {
                              if (
                                e.key === "ContextMenu" ||
                                (e.shiftKey && e.key === "F10")
                              ) {
                                e.preventDefault();
                                const rect =
                                  e.currentTarget.getBoundingClientRect();
                                setMenu({
                                  kind: "session",
                                  session,
                                  point: { x: rect.left + 20, y: rect.bottom },
                                });
                              }
                            }}
                          >
                            <MessageSquare size={12} />
                            <span>{session.title}</span>
                            {session.pinned && (
                              <Pin size={10} className="pinned-mark" />
                            )}
                          </button>
                          <div className="row-actions">
                            <button
                              className="icon-button"
                              title={session.pinned ? "取消置顶" : "置顶"}
                              aria-label={
                                (session.pinned
                                  ? "取消置顶聊天 "
                                  : "置顶聊天 ") + session.title
                              }
                              onClick={() =>
                                void sessionChange(session, {
                                  pinned: !session.pinned,
                                })
                              }
                            >
                              {pinIcon(session.pinned)}
                            </button>
                            <button
                              className="icon-button"
                              title={session.archived ? "恢复聊天" : "归档"}
                              aria-label={
                                (session.archived ? "恢复聊天 " : "归档聊天 ") +
                                session.title
                              }
                              onClick={() =>
                                void sessionChange(session, {
                                  archived: !session.archived,
                                })
                              }
                            >
                              {session.archived ? (
                                <ArchiveRestore size={14} />
                              ) : (
                                <Archive size={14} />
                              )}
                            </button>
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>
                </div>
              </section>
            );
          })}

        {visibleProjects.length === 0 && trimmedQuery && (
          <div className="project-empty-state" role="status">
            <SearchX size={18} aria-hidden="true" />
            <p>未找到与「{trimmedQuery}」匹配的会话</p>
            {onClearQuery && (
              <button
                type="button"
                className="project-empty-action"
                onClick={onClearQuery}
              >
                清空搜索
              </button>
            )}
          </div>
        )}

        {visibleProjects.length === 0 && !trimmedQuery && archived && (
          <div className="project-empty-state" role="status">
            <Archive size={18} aria-hidden="true" />
            <p>暂无归档会话</p>
            {onToggleArchived && (
              <button
                type="button"
                className="project-empty-action"
                onClick={onToggleArchived}
              >
                返回活跃会话
              </button>
            )}
          </div>
        )}
      </div>
      {menu && (
        <Menu
          point={menu.point}
          label={menu.kind === "project" ? "项目操作" : "聊天操作"}
          onClose={closeMenu}
        >
          {menu.kind === "project" ? (
            <>
              <button
                role="menuitem"
                onClick={() =>
                  void run(() =>
                    api("/projects/" + menu.project.id, "PATCH", {
                      pinned: !menu.project.pinned,
                    }),
                  )
                }
              >
                {pinIcon(menu.project.pinned)}
                {menu.project.pinned ? "取消置顶" : "置顶"}
              </button>
              <button role="menuitem" onClick={() => edit(menu.project)}>
                <Settings2 size={15} />
                编辑
              </button>
              <div role="separator" />
              <button
                role="menuitem"
                disabled={menu.project.executor_id !== "local"}
                title={
                  menu.project.executor_id !== "local"
                    ? "源文件夹位于服务器"
                    : ""
                }
                onClick={() => {
                  if (nativeFolders) void run(() => api("/projects/" + menu.project.id + "/reveal", "POST", {}));
                  else { setFolder(menu.project.root_uri); closeMenu(); }
                }}
              >
                <FolderOpen size={15} />
                {nativeFolders ? "在本地文件夹中显示" : "浏览项目文件夹"}
              </button>
              <div role="separator" />
              <button
                role="menuitem"
                onClick={() =>
                  void run(
                    () =>
                      api(
                        "/projects/" + menu.project.id + "/archive-sessions",
                        "POST",
                        {},
                      ),
                    projectSelected(menu.project.id),
                  )
                }
              >
                <Archive size={15} />
                归档聊天
              </button>
              <div role="separator" />
              <button
                role="menuitem"
                onClick={() =>
                  askRemove({ kind: "project", project: menu.project })
                }
              >
                <X size={15} />
                移除项目
              </button>
            </>
          ) : (
            <>
              <button role="menuitem" onClick={() => rename(menu.session)}>
                <SquarePen size={15} />
                重命名
              </button>
              <button role="menuitem" onClick={() => void copySessionLink(menu.session)}>
                <Link2 size={15} />
                复制会话链接
              </button>
              <button
                role="menuitem"
                onClick={() =>
                  void sessionChange(menu.session, {
                    pinned: !menu.session.pinned,
                  })
                }
              >
                {pinIcon(menu.session.pinned)}
                {menu.session.pinned ? "取消置顶" : "置顶"}
              </button>
              <button
                role="menuitem"
                onClick={() =>
                  void sessionChange(menu.session, {
                    archived: !menu.session.archived,
                  })
                }
              >
                {menu.session.archived ? (
                  <ArchiveRestore size={15} />
                ) : (
                  <Archive size={15} />
                )}{" "}
                {menu.session.archived ? "恢复聊天" : "归档"}
              </button>
              <div role="separator" />
              <button
                role="menuitem"
                className="danger-text"
                onClick={() =>
                  askRemove({ kind: "session", session: menu.session })
                }
              >
                <Trash2 size={15} />
                删除
              </button>
            </>
          )}
        </Menu>
      )}
      {folder && <Dialog title="项目文件夹" onClose={() => setFolder(null)}>
        <div className="sheet-body"><FolderBrowser initialPath={folder} actionLabel="完成" onChoose={() => setFolder(null)} onCancel={() => setFolder(null)} /></div>
      </Dialog>}
      {editor && (
        <Dialog title="编辑项目" onClose={() => setEditor(null)}>
          <div className="sheet-body">
            <ProjectSettings
              project={editor}
              onDone={() => {
                setEditor(null);
                onChange();
              }}
              onClose={() => setEditor(null)}
              onRemove={() => askRemove({ kind: "project", project: editor })}
            />
          </div>
        </Dialog>
      )}
      {removal && (
        <Dialog
          title={removal.kind === "project" ? "移除项目" : "删除聊天"}
          onClose={() => {
            if (!removing) setRemoval(null);
          }}
        >
          <div className="sheet-body confirmation-body">
            <strong className="confirmation-name">
              {removal.kind === "project"
                ? removal.project.name
                : removal.session.title}
            </strong>
            <p>
              {removal.kind === "project"
                ? "从工作台移除此项目，本地文件和历史记录保留。"
                : "从列表删除此聊天，关联实验和研究证据保留。"}
            </p>
            <footer className="form-footer">
              <button
                type="button"
                disabled={removing}
                onClick={() => setRemoval(null)}
              >
                取消
              </button>
              <button
                className="danger-button solid"
                disabled={removing}
                onClick={async () => {
                  setRemoving(true);
                  try {
                    const project = removal.kind === "project";
                    await api(
                      (project ? "/projects/" : "/sessions/") +
                        (project ? removal.project.id : removal.session.id),
                      "DELETE",
                      {},
                    );
                    const clear = project
                      ? projectSelected(removal.project.id)
                      : sid === removal.session.id;
                    if (clear) onSelect(null);
                    if (project) setEditor(null);
                    setRemoval(null);
                    onChange(!clear);
                  } catch (e) {
                    onError(String(e));
                  } finally {
                    setRemoving(false);
                  }
                }}
              >
                {removing
                  ? "处理中…"
                  : removal.kind === "project"
                    ? "移除项目"
                    : "删除聊天"}
              </button>
            </footer>
          </div>
        </Dialog>
      )}
    </>
  );
}
