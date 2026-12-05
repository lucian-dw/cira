import { displayName } from "./lib/brand";
import { workflowTitle } from "./lib/recordNames";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Archive,
  FolderOpen,
  Plus,
  Search,
  ChevronRight,
  PanelLeft,
  PanelRight,
  PlugZap,
  Sun,
  Moon,
  LibraryBig,
  FlaskConical,
  FilePenLine,
  Terminal,
  X,
  Server,
  CheckCircle2,
  AlertCircle,
  LoaderCircle,
  Compass,
  SlidersHorizontal,
} from "lucide-react";
import {
  api,
  statusLabel,
  type Project,
  type Session,
  type Json,
} from "./lib/api";
import { useSession } from "./lib/events";
import { cleanRemoteHost, useWorkspaceLocation } from "./lib/useWorkspaceLocation";
import { STORAGE_KEYS } from "./lib/storageKeys";
import { useReducedMotion } from "./lib/useReducedMotion";
import CiraLogo from "./components/CiraLogo";
import Conversation, {
  numericReceipt,
  revealStep,
  type Detail,
} from "./features/Conversation";
import Composer, { type ExperimentModalityId } from "./features/Composer";
import DetailSheet, { OpenProject } from "./features/Sheets";
import DatasetBoard from "./features/datasetBoard/DatasetBoard";
import type { DraftPreset } from "./features/datasetBoard/types";
import ProjectNavigation from "./features/ProjectNavigation";
import ScienceSetup, { personas } from "./features/ScienceSetup";
import { WorkflowRail } from "./features/WorkflowPanel";
import useScientificWorkflows from "./lib/useScientificWorkflows";
import { isActiveWorkflow, proposalRevisionSignal } from "./lib/workflowState";
import { algorithmLabel } from "./lib/algorithmPresentation";
import Select from "./components/ui/Select";
import "./styles/workflows.css";

const IS_MAC =
  typeof navigator !== "undefined" &&
  /Mac|iPhone|iPad|iPod/i.test(navigator.platform || navigator.userAgent);

const EXPERIMENT_OBJECTIVES: Record<ExperimentModalityId, string> = {
  ct: "CT 断层重建与算法对照实验",
  mri: "MRI 欠采样重建实验",
  deconvolution: "图像反卷积复原实验",
  eit: "电阻抗层析电导率重建实验",
  fttt: "首达走时层析声速重建实验",
  usct: "超声 CT (USCT) 声速重建实验",
};

const COMMAND_FAILED_STATUSES = new Set([
  "failed",
  "unknown",
  "denied",
  "cancelled",
  "timed_out",
]);

function ResizeHandle({
  side,
  value,
  onChange,
}: {
  side: "left" | "right";
  value: number;
  onChange: (n: number) => void;
}) {
  const cleanup = useRef<(() => void) | null>(null);
  useEffect(() => () => cleanup.current?.(), []);
  const minW = side === "left" ? 200 : 340;
  const maxW = side === "left" ? 420 : 680;
  return (
    <div
      role="separator"
      tabIndex={0}
      aria-label={side === "left" ? "项目栏宽度" : "实验进度宽度"}
      aria-orientation="vertical"
      aria-valuenow={value}
      aria-valuemin={minW}
      aria-valuemax={maxW}
      className={"resize-handle " + side}
      onKeyDown={(e) => {
        if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
          e.preventDefault();
          onChange(
            Math.max(
              minW,
              Math.min(
                maxW,
                value +
                  (e.key === "ArrowRight" ? 16 : -16) *
                    (side === "left" ? 1 : -1),
              ),
            ),
          );
        }
      }}
      onPointerDown={(e) => {
        if (e.button !== 0) return;
        cleanup.current?.();
        const start = e.clientX;
        const origin = value;
        let next = origin;
        let frame = 0;
        e.currentTarget.setPointerCapture(e.pointerId);
        document.body.classList.add("is-resizing");
        const move = (event: PointerEvent) => {
          next = Math.max(minW, Math.min(maxW,
            origin + (event.clientX - start) * (side === "left" ? 1 : -1)));
          if (!frame) frame = requestAnimationFrame(() => { frame = 0; onChange(next); });
        };
        const done = () => {
          if (frame) { cancelAnimationFrame(frame); onChange(next); }
          document.body.classList.remove("is-resizing");
          window.removeEventListener("pointermove", move);
          window.removeEventListener("pointerup", done);
          window.removeEventListener("pointercancel", done);
          cleanup.current = null;
        };
        cleanup.current = done;
        window.addEventListener("pointermove", move);
        window.addEventListener("pointerup", done);
        window.addEventListener("pointercancel", done);
      }}
    />
  );
}

export default function App() {
  const workspaceLocation = useWorkspaceLocation();
  const remoteWorkspace = workspaceLocation && workspaceLocation.mode !== "local";
  const [ready, setReady] = useState(false);
  const [projects, setProjects] = useState<Project[]>([]);
  const [byProject, setByProject] = useState<Record<string, Session[]>>({});
  const [sid, setSid] = useState<string | null>(() =>
    location.hash.startsWith("#session/")
      ? decodeURIComponent(location.hash.slice(9))
      : localStorage.getItem(STORAGE_KEYS.session),
  );
  const [capabilities, setCapabilities] = useState<Json>({
    profiles: [],
    executors: ["local"],
  });
  const { snapshot, error, clearError, connected, refresh, loadOlder } = useSession(sid);
  const [query, setQuery] = useState("");
  const [leftOpen, setLeftOpen] = useState(innerWidth >= 1100);
  const [rightOpen, setRightOpen] = useState(innerWidth >= 1200);
  const [leftWidth, setLeftWidth] = useState(236);
  const [rightWidth, setRightWidth] = useState(360);
  // Configuration lives in the conversation; this rail reads the same workflow state.
  const [tab, setTab] = useState<"workbench" | "experiments">("workbench");
  const [activeDraftId, setActiveDraftId] = useState<string | null>(null);
  const [draftFocusRequest, setDraftFocusRequest] = useState<{ id: string; key: number } | null>(null);
  const [setup, setSetup] = useState<number | null>(null);
  const [preference, setPreference] = useState<Json>({
    persona_id: "researcher",
  });
  const [sheet, setSheet] = useState<Detail | null>(null);
  const [opening, setOpening] = useState<"local" | "remote" | null>(null);
  const [dark, setDark] = useState(
    () => localStorage.getItem(STORAGE_KEYS.theme) === "dark",
  );
  const [notice, setNotice] = useState<string | null>(null);
  const [archived, setArchived] = useState(false);
  const [railUnread, setRailUnread] = useState(false);
  const [creatingExperiment, setCreatingExperiment] = useState(false);
  const reloadSeqRef = useRef(0);
  const reducedMotion = useReducedMotion();

  const workflow = useScientificWorkflows(
    snapshot?.metadata.id ?? sid,
    snapshot?.project.id ?? null,
    proposalRevisionSignal(snapshot?.intents ?? []),
  );

  const hasRunningWorkflow = useMemo(
    () => workflow.flows.some((flow) => isActiveWorkflow(flow)),
    [workflow.flows],
  );
  const hasFailedWorkflow = useMemo(
    () =>
      workflow.flows.some(
        (flow) =>
          flow.status === "failed" || flow.status === "completed_with_failures",
      ),
    [workflow.flows],
  );
  const workflowSignal = useMemo(() => {
    const draftSig = workflow.drafts
      .map((d) => `${d.id}:${d.revision}`)
      .sort()
      .join(",");
    const flowSig = workflow.flows
      .map((f) => {
        const nodeStates = Object.entries(
          (f.nodes ?? {}) as Record<string, Json>,
        )
          .map(([k, v]) => `${k}=${v?.state ?? ""}`)
          .sort()
          .join(";");
        return `${f.id}:${f.status}:${f.paused ? "p" : "r"}:${nodeStates}`;
      })
      .sort()
      .join(",");
    return `${draftSig}|${flowSig}`;
  }, [workflow.drafts, workflow.flows]);

  const seenWorkflowRef = useRef<{ sid: string | null; signal: string }>({
    sid,
    signal: workflowSignal,
  });

  useEffect(() => {
    const prev = seenWorkflowRef.current;
    if (prev.sid !== sid) {
      seenWorkflowRef.current = { sid, signal: workflowSignal };
      setRailUnread(false);
      return;
    }
    if (rightOpen) {
      seenWorkflowRef.current = { sid, signal: workflowSignal };
      setRailUnread(false);
      return;
    }
    if (prev.signal !== workflowSignal) {
      seenWorkflowRef.current = { sid, signal: workflowSignal };
      if (workflow.drafts.length > 0 || workflow.flows.length > 0) {
        setRailUnread(true);
      }
    }
  }, [
    sid,
    rightOpen,
    workflowSignal,
    workflow.drafts.length,
    workflow.flows.length,
  ]);

  const pendingDrafts = useMemo(
    () =>
      workflow.drafts.filter(
        (draft) =>
          !workflow.flows.some(
            (flow) =>
              flow.draft_id === draft.id &&
              flow.draft_revision === draft.revision,
          ),
      ),
    [workflow.drafts, workflow.flows],
  );
  const pendingDraftCount = pendingDrafts.length;

  const handleFocusPending = useCallback(() => {
    const approvalCard = document.querySelector<HTMLElement>(
      ".approval-card:not(.approval-card-resolved)",
    );
    if (approvalCard) {
      const collapsedAncestor = approvalCard.closest(
        ".collapse-wrapper:not(.open)",
      );
      if (collapsedAncestor) {
        const pendingApproval = snapshot?.approvals.find((a) =>
          ["awaiting_user", "awaiting_review"].includes(a.status),
        );
        if (pendingApproval) {
          revealStep(pendingApproval.intent_id);
          return;
        }
      }
      approvalCard.scrollIntoView({
        block: "center",
        behavior: reducedMotion ? "instant" : "smooth",
      });
      const focusable = approvalCard.querySelector<HTMLElement>(
        "button:not(:disabled), [tabindex]",
      );
      focusable?.focus({ preventScroll: true });
      return;
    }
    const firstPending = pendingDrafts[0];
    if (firstPending) {
      setDraftFocusRequest({ id: firstPending.id, key: Date.now() });
    }
  }, [pendingDrafts, reducedMotion, snapshot?.approvals]);

  // Keep the selected experiment stable across status refreshes.
  useEffect(() => {
    if (workflow.drafts.length > 0) {
      const latest = workflow.drafts[workflow.drafts.length - 1];
      if (!activeDraftId || !workflow.drafts.some((d) => d.id === activeDraftId)) {
        setActiveDraftId(latest.id);
      }
    } else {
      setActiveDraftId(null);
    }
  }, [workflow.drafts, activeDraftId]);

  // 监听主对话流或顶部触发的「在右侧实验台打开」事件
  const handleOpenRailWorkbench = useCallback((draftId?: string) => {
    setRightOpen(true);
    setTab("workbench");
    if (draftId) setActiveDraftId(draftId);
  }, []);

  useEffect(() => {
    const onOpenWorkbench = (e: Event) => {
      const detail = (e as CustomEvent<{ draftId?: string }>).detail;
      handleOpenRailWorkbench(detail?.draftId);
    };
    const onOpenSetup = (e: Event) => {
      const stepNum = (e as CustomEvent<number>).detail;
      setSetup(typeof stepNum === "number" ? stepNum : 0);
    };
    window.addEventListener("cira:open-workbench", onOpenWorkbench);
    window.addEventListener("cira:open-setup", onOpenSetup);
    return () => {
      window.removeEventListener("cira:open-workbench", onOpenWorkbench);
      window.removeEventListener("cira:open-setup", onOpenSetup);
    };
  }, [handleOpenRailWorkbench]);

  const select = useCallback((value: string | null) => {
    setSid(value);
    if (value) localStorage.setItem("cira.session", value);
    else localStorage.removeItem("cira.session");
    history.replaceState(
      null,
      "",
      value ? "#session/" + encodeURIComponent(value) : "#",
    );
    if (innerWidth < 1100) setLeftOpen(false);
  }, []);

  useEffect(() => {
    const navigate = () => {
      const value = location.hash.startsWith("#session/")
        ? decodeURIComponent(location.hash.slice(9))
        : null;
      setSid(value);
      if (value) localStorage.setItem("cira.session", value);
      else localStorage.removeItem("cira.session");
    };
    window.addEventListener("hashchange", navigate);
    window.addEventListener("popstate", navigate);
    return () => {
      window.removeEventListener("hashchange", navigate);
      window.removeEventListener("popstate", navigate);
    };
  }, []);

  const reload = useCallback(async () => {
    const seq = ++reloadSeqRef.current;
    try {
      const values = await api<Project[]>("/projects");
      if (seq !== reloadSeqRef.current) return;
      setProjects(values);
      const lists = await Promise.all(
        values.map((p) =>
          api<Session[]>(
            "/projects/" + p.id + "/sessions?archived=" + archived,
          ),
        ),
      );
      if (seq !== reloadSeqRef.current) return;
      setByProject(Object.fromEntries(values.map((p, i) => [p.id, lists[i]])));
      const [modelCapabilities, system] = await Promise.all([
        api("/model-capabilities"),
        api("/system"),
      ]);
      if (seq !== reloadSeqRef.current) return;
      setCapabilities({ ...modelCapabilities, system });
      setReady(true);
    } catch (e) {
      if (seq === reloadSeqRef.current) setNotice(String(e));
    }
  }, [archived]);

  useEffect(() => {
    void reload();
  }, [reload]);

  useEffect(() => {
    void Promise.all([api("/onboarding"), api("/preferences/persona")])
      .then(([o, p]) => {
        setPreference(p);
        if (["not_started", "in_progress"].includes(o.status))
          setSetup(o.step ?? 0);
      })
      .catch((e) => setNotice(String(e)));
  }, []);

  useEffect(() => {
    const open = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "o") {
        e.preventDefault();
        setOpening("local");
      }
    };
    window.addEventListener("keydown", open);
    return () => window.removeEventListener("keydown", open);
  }, []);

  useEffect(() => {
    document.documentElement.dataset.theme = dark ? "dark" : "light";
    localStorage.setItem("cira.theme", dark ? "dark" : "light");
  }, [dark]);

  useEffect(() => {
    const media = matchMedia("(max-width:1099px)");
    const change = () => {
      if (media.matches) {
        setLeftOpen(false);
        setRightOpen(false);
      }
    };
    media.addEventListener("change", change);
    return () => media.removeEventListener("change", change);
  }, []);

  useEffect(() => {
    if (snapshot)
      setByProject((old) => ({
        ...old,
        [snapshot.metadata.project_id]: (
          old[snapshot.metadata.project_id] ?? []
        ).map((s) => (s.id === snapshot.metadata.id ? snapshot.metadata : s)),
      }));
  }, [snapshot?.metadata]);

  useEffect(() => {
    if (!notice) return;
    const timer = setTimeout(() => setNotice(null), 7000);
    return () => clearTimeout(timer);
  }, [notice]);

  const afterChange = (refreshActive = true) => {
    void reload();
    if (refreshActive) void refresh();
  };

  const openDetail = (value: Detail) => setSheet(value);

  const create = async (pid: string) => {
    try {
      const session = await api<Session>(
        "/projects/" + pid + "/sessions",
        "POST",
        {},
      );
      // The creation receipt already contains the session; avoid a full app reload.
      setByProject((old) => ({
        ...old,
        [pid]: [session, ...(old[pid] ?? []).filter((s) => s.id !== session.id)]
          .sort((a, b) => Number(b.pinned) - Number(a.pinned)),
      }));
      select(session.id);
    } catch (e) {
      setNotice(String(e));
    }
  };

  const name = snapshot?.project.name ?? displayName;
  const apiReady =
    !!capabilities.system?.api_configured &&
    capabilities.system?.api_enabled !== false;
  const remoteWorkspaceHost = remoteWorkspace
    ? cleanRemoteHost(workspaceLocation.host)
    : undefined;
  const activeRemoteHost =
    cleanRemoteHost(snapshot?.project.executor_id) ?? remoteWorkspaceHost;

  const inspection = snapshot?.inspector;
  const fileChanges = inspection?.changes ?? [];
  const commandIntents = inspection?.commands ?? [];
  const hasCodeOrCommandActivity =
    Boolean(inspection?.counts.actions) ||
    commandIntents.length > 0 ||
    fileChanges.length > 0;
  const currentPersona =
    snapshot?.metadata.settings.persona_id ?? preference.persona_id ?? "researcher";

  const submitExperimentDraft = useCallback(
    async (payload: Json): Promise<boolean> => {
      if (creatingExperiment) return false;
      setCreatingExperiment(true);
      try {
        const created = await api<Json>("/workflow-drafts", "POST", payload);
        workflow.upsertDraft(created);
        setActiveDraftId(created.id);
        setDraftFocusRequest({ id: created.id, key: Date.now() });
        return true;
      } catch (e) {
        setNotice(String(e));
        return false;
      } finally {
        setCreatingExperiment(false);
      }
    },
    [creatingExperiment, workflow],
  );
  const handleCreateExperiment = useCallback(
    async (libraryId: ExperimentModalityId) => {
      const activeSid = snapshot?.metadata.id ?? sid;
      if (!activeSid) return;
      const expectedKind = libraryId === "usct" ? null : `${libraryId}_case`;
      const firstMatchingAsset = expectedKind
        ? workflow.assets.find(
            (asset) =>
              asset.library_id === libraryId &&
              asset.kind === expectedKind &&
              !asset.archived &&
              asset.visibility !== "private_test",
          )
        : undefined;
      await submitExperimentDraft({
        session_id: activeSid,
        library_id: libraryId,
        environment_id: workflow.environment?.environment_id ?? "local",
        persona_id: currentPersona,
        objective: EXPERIMENT_OBJECTIVES[libraryId],
        ...(firstMatchingAsset
          ? { dataset: { asset_id: firstMatchingAsset.id } }
          : {}),
      });
    },
    [
      snapshot?.metadata.id,
      sid,
      workflow.assets,
      workflow.environment?.environment_id,
      currentPersona,
      submitExperimentDraft,
    ],
  );
  const handleCreateExperimentFromAsset = useCallback(
    async (preset: DraftPreset, datasetName: string): Promise<boolean> => {
      const activeSid = snapshot?.metadata.id ?? sid;
      if (!activeSid) {
        setNotice("请先打开或新建一个会话后再创建实验。");
        return false;
      }
      return submitExperimentDraft({
        session_id: activeSid,
        library_id: preset.library_id,
        environment_id: workflow.environment?.environment_id ?? "local",
        persona_id: currentPersona,
        objective: `${EXPERIMENT_OBJECTIVES[preset.library_id]}（${datasetName}）`,
        dataset: preset.dataset,
        ...(preset.observation ? { observation: preset.observation } : {}),
      });
    },
    [
      snapshot?.metadata.id,
      sid,
      workflow.environment?.environment_id,
      currentPersona,
      submitExperimentDraft,
    ],
  );
  const selectedDraft =
    workflow.drafts.find((d) => d.id === activeDraftId) ??
    workflow.drafts[workflow.drafts.length - 1] ??
    null;

  return (
    <div
      className={
        "app-shell " +
        (leftOpen ? "left-open " : "") +
        (rightOpen ? "right-open " : "")
      }
      data-ready={ready}
      style={
        {
          "--left-width": leftWidth + "px",
          "--right-width": rightWidth + "px",
        } as React.CSSProperties
      }
    >
      {leftOpen && (
        <button
          className="mobile-scrim left-scrim"
          aria-label="收起项目栏"
          onClick={() => setLeftOpen(false)}
        />
      )}

      <aside
        className="project-sidebar"
        aria-label="项目与会话"
        inert={!leftOpen}
        aria-hidden={!leftOpen}
      >
        <div className="sidebar-content">
          <header className="brand-row">
            <button className="brand" aria-label={displayName} onClick={() => select(null)}>
              <CiraLogo variant="compact" height={26} decorative />
            </button>
            <button
              className="icon-button"
              aria-label="收起项目栏"
              onClick={() => setLeftOpen(false)}
            >
              <PanelLeft size={16} />
            </button>
          </header>

          <div className="project-open-actions">
            <button
              className="open-project"
              onClick={() => setOpening("local")}
            >
              <Plus size={15} />
              <span>打开项目</span>
              <span className="shortcut">{IS_MAC ? "⌘ O" : "Ctrl+O"}</span>
            </button>
            {capabilities.executors.some(
              (value: string) => value !== "local",
            ) && (
              <button
                className="icon-button"
                aria-label="打开服务器项目"
                title="打开服务器项目"
                onClick={() => setOpening("remote")}
              >
                <Server size={16} />
              </button>
            )}
          </div>

          <div className="sidebar-search-row">
            <label className="sidebar-search">
              <Search size={13} />
              <input
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="搜索…"
                aria-label="搜索项目与会话"
              />
            </label>
            <button
              type="button"
              className={"icon-button sidebar-archive-toggle" + (archived ? " is-active" : "")}
              aria-pressed={archived}
              aria-label={archived ? "返回活跃会话" : "查看归档会话"}
              title={archived ? "返回活跃会话" : "查看归档会话"}
              onClick={() => setArchived((v) => !v)}
            >
              <Archive size={14} aria-hidden="true" />
            </button>
          </div>

          <ProjectNavigation
            projects={projects}
            byProject={byProject}
            query={query}
            sid={sid}
            archived={archived}
            onSelect={select}
            onCreate={create}
            onDetail={openDetail}
            onChange={afterChange}
            onError={setNotice}
            onToggleArchived={() => setArchived((v) => !v)}
            onClearQuery={() => setQuery("")}
            workspaceHost={remoteWorkspaceHost}
          />

          <footer className="sidebar-footer">
            <div className="sidebar-nav-group" role="group" aria-label="科研资产">
              <button
                onClick={() =>
                  openDetail({
                    title: "研究档案",
                    kind: "research-archive",
                    data: {},
                  })
                }
              >
                <LibraryBig size={14} aria-hidden="true" />
                <span>研究档案</span>
              </button>
              <button onClick={() => setSetup(2)}>
                <FlaskConical size={14} aria-hidden="true" />
                <span>算法库</span>
              </button>
            </div>
            <div className="sidebar-nav-group" role="group" aria-label="工作台环境">
              <button
                className={remoteWorkspace ? "sidebar-active-environment" : ""}
                onClick={() => setSetup(1)}
                title={
                  remoteWorkspace
                    ? `远程工作台 · ${remoteWorkspaceHost ?? workspaceLocation.host}`
                    : "运行环境与 SSH"
                }
              >
                <Server size={14} aria-hidden="true" />
                <span>运行环境</span>
                {remoteWorkspace && (
                  <small className="connection-summary">
                    <i
                      className="sidebar-status-dot is-ready"
                      aria-hidden="true"
                    />
                    {remoteWorkspaceHost ?? workspaceLocation.host}
                  </small>
                )}
              </button>
              <button onClick={() => setSetup(0)}>
                <Compass size={14} aria-hidden="true" />
                <span>引导设置</span>
              </button>
              <button
                title={apiReady ? "API 连接（已配置）" : "API 连接（未配置）"}
                onClick={() =>
                  openDetail({
                    title: "API 连接",
                    kind: "connections",
                    data: {},
                  })
                }
              >
                <PlugZap size={14} aria-hidden="true" />
                <span>API 连接</span>
                <small className="connection-summary">
                  <i
                    className={`sidebar-status-dot${apiReady ? " is-ready" : ""}`}
                    aria-hidden="true"
                  />
                  <span className="sr-only">{apiReady ? "已配置" : "未配置"}</span>
                </small>
              </button>
            </div>
            <div className="sidebar-bottom">
              <button
                className="icon-button"
                aria-label={dark ? "切换浅色" : "切换深色"}
                title={dark ? "切换浅色" : "切换深色"}
                onClick={() => setDark(!dark)}
              >
                {dark ? <Sun size={15} /> : <Moon size={15} />}
              </button>
            </div>
          </footer>
        </div>
      </aside>

      {leftOpen && (
        <ResizeHandle side="left" value={leftWidth} onChange={setLeftWidth} />
      )}

      <main className="main-pane">
        <header className="topbar">
          <div className="topbar-left">
            {!leftOpen && (
              <button
                className="icon-button"
                aria-label="展开项目栏"
                onClick={() => setLeftOpen(true)}
              >
                <PanelLeft size={17} />
              </button>
            )}
            <span
              className="breadcrumb-project"
              title={
                snapshot?.project.root_uri
                  ? `${snapshot.project.executor_id === "local" ? "本地项目" : (cleanRemoteHost(snapshot.project.executor_id) ?? snapshot.project.executor_id)} · ${snapshot.project.root_uri}`
                  : undefined
              }
            >
              {name}
            </span>
            {snapshot && (
              <>
                <span className="breadcrumb-sep">/</span>
                <h1
                  className="breadcrumb-session"
                  title={snapshot.metadata.title}
                >
                  {snapshot.metadata.title}
                </h1>
              </>
            )}
          </div>

          <div className="topbar-right">
            {snapshot && <DatasetBoard
              key={snapshot.project.id}
              projectId={snapshot.project.id}
              projectName={snapshot.project.name}
              assets={workflow.assets}
              onAssetChange={workflow.updateAsset}
              preferredId={selectedDraft?.dataset?.asset_id}
              loading={workflow.loading}
              stale={workflow.stale}
              onRefresh={workflow.refresh}
              creatingExperiment={creatingExperiment}
              onCreateExperimentFromAsset={handleCreateExperimentFromAsset}
            />}
            <Select
              className="persona-switch"
              aria-label="协作方式"
              value={currentPersona}
              disabled={!!snapshot?.turns.some((turn) => !turn.finish_reason)}
              title={
                snapshot?.turns.some((turn) => !turn.finish_reason)
                  ? "本轮结束后可切换协作方式"
                  : "选择协作方式"
              }
              options={personas.map((persona) => ({
                value: persona.id,
                label: persona.name,
                description: persona.description,
              }))}
              onValueChange={(id) => {
                void api("/preferences/persona", "PUT", { persona_id: id })
                  .then(setPreference)
                  .then(() =>
                    sid
                      ? api("/sessions/" + sid + "/settings", "PATCH", {
                          persona_id: id,
                        }).then(() => refresh())
                      : undefined,
                  )
                  .catch((error) => setNotice(String(error)));
              }}
            />
            <button
              className={"rail-toggle-pill " + (rightOpen ? "is-open" : "")}
              aria-label={rightOpen ? "收起实验进度" : "打开右侧实验进度"}
              title={rightOpen ? "收起实验进度" : "打开右侧实验进度"}
              onClick={() => setRightOpen(!rightOpen)}
            >
              <SlidersHorizontal size={13} aria-hidden="true" />
              <span>实验进度</span>
              {!rightOpen && (railUnread || hasRunningWorkflow) && (
                <span
                  className={`rail-alert-dot${hasFailedWorkflow && railUnread ? " is-danger" : ""}`}
                  aria-label={
                    hasRunningWorkflow ? "实验运行中" : "有新的实验进展"
                  }
                />
              )}
              {workflow.drafts.length > 0 && (
                <em className="rail-count-badge">{workflow.drafts.length}</em>
              )}
              <PanelRight size={14} aria-hidden="true" />
            </button>
          </div>
        </header>

        {capabilities.system?.worker?.upgrade_required && (
          <div className="connection-notice" role="status">
            <AlertCircle size={14} />
            <span>后台待更新 · 当前任务保留，任务结束后可重试</span>
            <button onClick={() => void api("/worker", "POST", {})
              .then((result) => { setNotice(result.message ?? "后台已更新"); return reload(); })
              .catch((error) => setNotice(String(error)))}>
              更新后台
            </button>
          </div>
        )}

        {snapshot ? (
          <>
            <Conversation
              key={`conversation-${snapshot.metadata.id}`}
              snapshot={snapshot}
              workflow={workflow}
              openDetail={openDetail}
              refresh={refresh}
              onError={setNotice}
              loadOlder={loadOlder}
              onSetup={() => setSetup(2)}
              connected={connected}
              onOpenRail={handleOpenRailWorkbench}
              draftFocusRequest={draftFocusRequest}
              onResult={(study_id) =>
                openDetail({
                  title: "科研专业工作台",
                  kind: "professional",
                  data: { study_id },
                })
              }
            />
            {!connected && (
              <div className="connection-notice" role="status">
                <LoaderCircle size={14} className="spinner" aria-hidden="true" />
                <span>正在恢复连接</span>
                <button onClick={() => void refresh()}>重试</button>
              </div>
            )}
            <Composer
              key={`composer-${snapshot.metadata.id}`}
              snapshot={snapshot}
              profiles={capabilities.profiles}
              apiConfigured={apiReady}
              onError={setNotice}
              refresh={refresh}
              openDetail={openDetail}
              pendingDraftCount={pendingDraftCount}
              onFocusPending={handleFocusPending}
              onCreateExperiment={handleCreateExperiment}
              creatingExperiment={creatingExperiment}
              onSent={() => {
                void reload();
                void workflow.refresh();
              }}
            />
          </>
        ) : (
          <div className="welcome">
            <CiraLogo variant="hero" height={64} className="welcome-logo" label={displayName} />
            <h1>探索成像与反问题</h1>
            <button className="primary" onClick={() => setOpening("local")}>
              <FolderOpen size={15} />
              打开项目
            </button>
            {error && <p className="form-error">{error}</p>}
          </div>
        )}
      </main>

      {rightOpen && (
        <ResizeHandle
          side="right"
          value={rightWidth}
          onChange={setRightWidth}
        />
      )}

      {/* ====================================================================
          右侧科学工作台 (Right Workbench Rail)：
          1. 实验 (workbench)：当前实验进度、实时收敛曲线、指标对照与重建预览
          2. 代码与命令 (experiments)：文件改动 Diff 与命令检验回执
         ==================================================================== */}
      <aside
        className="right-rail"
        aria-label="科学实验进度与诊断"
        inert={!rightOpen}
        aria-hidden={!rightOpen}
      >
        <div className="rail-content">
          <header
            className="rail-tabs"
            role="tablist"
            aria-label="实验信息"
            onKeyDown={(event) => {
              if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
              const tabs = [...event.currentTarget.querySelectorAll<HTMLButtonElement>('[role="tab"]')];
              const index = tabs.indexOf(document.activeElement as HTMLButtonElement);
              if (index < 0) return;
              event.preventDefault();
              const next = event.key === "Home" ? 0 : event.key === "End" ? tabs.length - 1 : (index + (event.key === "ArrowRight" ? 1 : -1) + tabs.length) % tabs.length;
              tabs[next]?.focus();
              tabs[next]?.click();
            }}
          >
            <button
              role="tab"
              id="rail-tab-workbench"
              aria-controls="rail-panel-workbench"
              aria-selected={tab === "workbench"}
              tabIndex={tab === "workbench" ? 0 : -1}
              className={tab === "workbench" ? "selected" : ""}
              onClick={() => setTab("workbench")}
            >
              <FlaskConical size={13} aria-hidden="true" />
              实验
              {workflow.drafts.length > 0 && (
                <span className="tab-dot-count">{workflow.drafts.length}</span>
              )}
            </button>
            <button
              role="tab"
              id="rail-tab-experiments"
              aria-controls="rail-panel-experiments"
              aria-selected={tab === "experiments"}
              tabIndex={tab === "experiments" ? 0 : -1}
              className={tab === "experiments" ? "selected" : ""}
              onClick={() => setTab("experiments")}
            >
              <Terminal size={13} aria-hidden="true" />
              代码与命令
            </button>
            <div className="rail-header-tools">
              <button
                className="icon-button rail-close"
                aria-label="关闭详情栏"
                onClick={() => setRightOpen(false)}
              >
                <X size={15} />
              </button>
            </div>
          </header>

          {tab === "workbench" ? (
            <div className="rail-workbench-scroll" role="tabpanel" id="rail-panel-workbench" aria-labelledby="rail-tab-workbench">
              {workflow.drafts.length > 1 && (
                <div className="rail-workbench-picker">
                  <Select
                    aria-label="当前实验"
                    value={selectedDraft?.id ?? ""}
                    onValueChange={setActiveDraftId}
                    options={workflow.drafts.map((d) => ({
                      value: d.id,
                      label: workflowTitle(d),
                      description: (d.methods ?? []).map((m: Json) => algorithmLabel(d.library_id, m.algorithm_id)).join(" · "),
                    }))}
                  />
                </div>
              )}
              <WorkflowRail
                draft={selectedDraft ?? undefined}
                flows={selectedDraft
                  ? workflow.flows.filter((flow) => flow.draft_id === selectedDraft.id)
                  : workflow.flows}
                controller={workflow}
                onEdit={(id) => setDraftFocusRequest({ id, key: Date.now() })}
                onSourceRun={(id) => openDetail({
                  title: "原重建记录", kind: "text",
                  data: { evidence_url: `evidence:run/${encodeURIComponent(id)}`, session_id: snapshot?.metadata.id ?? sid },
                })}
                onResult={(study_id) => openDetail({
                  title: "实验结果",
                  kind: "professional",
                  data: { study_id },
                })}
              />
            </div>
          ) : (
            <div className="experiment-list" role="tabpanel" id="rail-panel-experiments" aria-labelledby="rail-tab-experiments">
              {hasCodeOrCommandActivity ? (
                <div className="inspector-section">
                  <div className="inspector-section-title">代码改动与命令回执</div>
                  {!!inspection?.counts.actions && (
                    <div className="verification-summary-grid">
                      <div className="metric-card">
                        <span className="metric-label">执行动作</span>
                        <strong className="metric-num">
                          {inspection?.counts.actions ?? 0}
                        </strong>
                      </div>
                      <div className="metric-card">
                        <span className="metric-label">修改文件</span>
                        <strong className="metric-num">
                          {inspection?.counts.files ?? 0}
                        </strong>
                      </div>
                      <div className="metric-card">
                        <span className="metric-label">命令检验</span>
                        <strong className="metric-num">
                          {inspection?.counts.commands ?? 0}
                        </strong>
                      </div>
                    </div>
                  )}

                  {fileChanges.length > 0 && (
                    <div className="inspector-card-list">
                      {fileChanges.map((change) => (
                        <button
                          key={change.path}
                          className="inspector-diff-btn"
                          onClick={() =>
                            openDetail({
                              title: "代码改动 Diff",
                              kind: "changes",
                              data: { task_id: change.task_id },
                            })
                          }
                        >
                          <FilePenLine size={13} aria-hidden="true" />
                          <span className="truncate-code">
                            查看 {change.path} 修改对比
                          </span>
                          <ChevronRight size={13} aria-hidden="true" />
                        </button>
                      ))}
                    </div>
                  )}

                  {commandIntents.length > 0 && (
                    <div className="inspector-card-list">
                      {commandIntents.map((cmd) => {
                        const out = cmd.output;
                        const metrics = numericReceipt(out);
                        const firstLine = String(out)
                          .split("\n")
                          .map((l) => l.trim())
                          .filter(Boolean)
                          .pop();
                        const cmdLive = [
                          "running",
                          "submitting",
                          "prepared",
                          "dispatched",
                        ].includes(cmd.status);
                        const cmdError =
                          COMMAND_FAILED_STATUSES.has(cmd.status) ||
                          (cmd.exit_code != null && cmd.exit_code !== 0);
                        return (
                          <button
                            key={cmd.intent_id}
                            className={`inspector-item-card${cmdError ? " is-error" : ""}`}
                            onClick={() => {
                              if (
                                document.getElementById("step-" + cmd.intent_id)
                              )
                                revealStep(cmd.intent_id);
                              else
                                openDetail({
                                  title: "命令回执",
                                  kind: "text",
                                  data: {
                                    text: `${cmd.command}\n\n${out}`,
                                    session_id: sid,
                                  },
                                });
                            }}
                          >
                            <div className="inspector-item-head">
                              <Terminal
                                size={13}
                                className={cmdError ? undefined : "accent-icon"}
                                aria-hidden="true"
                              />
                              <code className="truncate-code">{cmd.command}</code>
                              {cmd.status === "completed" &&
                              cmd.exit_code === 0 ? (
                                <CheckCircle2
                                  size={13}
                                  className="accent-icon"
                                  aria-label="命令成功"
                                />
                              ) : cmdLive ? (
                                <LoaderCircle
                                  size={13}
                                  className="spinner"
                                  aria-label="命令执行中"
                                />
                              ) : (
                                <AlertCircle
                                  size={13}
                                  aria-label={
                                    statusLabel[cmd.status] ?? cmd.status
                                  }
                                />
                              )}
                            </div>
                            {metrics.map((metric) => (
                              <div className="receipt-metric" key={metric.label}>
                                <span>{metric.label}</span>
                                <code>{metric.value}</code>
                              </div>
                            ))}
                            {!metrics.length && firstLine && (
                              <div className="inspector-item-output">
                                {firstLine}
                              </div>
                            )}
                            <div className="receipt-metric">
                              <span className="meta">
                                {statusLabel[cmd.status] ?? cmd.status}
                              </span>
                              <span className="inspector-item-head">
                                {activeRemoteHost && (
                                  <span
                                    className="inspector-host-pill"
                                    title={`远程工作台 · ${activeRemoteHost}`}
                                  >
                                    <Server size={10} aria-hidden="true" />
                                    {activeRemoteHost}
                                  </span>
                                )}
                                {cmd.exit_code != null && (
                                  <span
                                    className={`inspector-exit-pill ${cmd.exit_code === 0 ? "is-ok" : "is-error"}`}
                                  >
                                    exit {cmd.exit_code}
                                  </span>
                                )}
                              </span>
                            </div>
                          </button>
                        );
                      })}
                    </div>
                  )}
                </div>
              ) : (
                <div className="rail-empty">
                  <Terminal size={18} aria-hidden="true" />
                  <span>暂无记录</span>
                </div>
              )}
            </div>
          )}

          {snapshot && (
            <button
              className="rail-cost"
              onClick={() =>
                openDetail({
                  title: "模型费用",
                  kind: "costs",
                  data: { sid: snapshot.metadata.id },
                })
              }
            >
              <span>{snapshot.budget.requests} 次请求</span>
              <strong>
                {snapshot.budget.cost == null
                  ? "—"
                  : `$${snapshot.budget.cost.toFixed(5)}`}
              </strong>
            </button>
          )}
        </div>
      </aside>

      {(notice || error) && (
        <div className="toast animate-popover" role="alert">
          <span>{notice ?? error}</span>
          <button
            className="icon-button"
            aria-label="关闭提示"
            onClick={() => {
              setNotice(null);
              clearError();
            }}
          >
            <X size={14} />
          </button>
        </div>
      )}

      {opening && (
        <OpenProject
          executors={capabilities.executors}
          initialExecutor={
            opening === "remote"
              ? capabilities.executors.find(
                  (value: string) => value !== "local",
                )
              : "local"
          }
          onClose={() => setOpening(null)}
          onOpen={(value) => {
            setOpening(null);
            void reload();
            select(value);
          }}
        />
      )}
      {setup !== null && (
        <ScienceSetup
          initialStep={setup}
          onClose={() => setSetup(null)}
          onDone={() => {
            void reload();
            void api("/preferences/persona").then(setPreference);
            window.dispatchEvent(new Event("cira:capabilities-changed"));
          }}
        />
      )}

      {sheet && (
        <DetailSheet
          detail={sheet}
          snapshot={snapshot}
          onClose={() => setSheet(null)}
          onSession={(id) => { setSheet(null); select(id); }}
          onDone={afterChange}
        />
      )}
    </div>
  );
}
