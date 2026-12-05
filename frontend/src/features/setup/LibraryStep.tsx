import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowRight,
  ArrowUpCircle,
  Check,
  CheckCircle2,
  ChevronRight,
  CircleAlert,
  Download,
  ExternalLink,
  FolderOpen,
  GitBranch,
  LoaderCircle,
  RefreshCw,
  ScanLine,
  Terminal,
  Waves,
  Zap,
  X,
} from "lucide-react";
import { api, type Json } from "../../lib/api";
import { formatVariantLabel, variantGroupLabel } from "../../lib/algorithmNames";
import {
  algorithmDescription,
  libraryRepositories,
} from "../../lib/algorithmPresentation";
import Disclosure from "../../components/ui/Disclosure";
import Select from "../../components/ui/Select";
import { firstInstallHint, installPhases, libraryState } from "../../lib/libraryState";
import {
  algorithmReadiness,
  catalogDetailMessage,
} from "../../lib/imagingLibraries";
import {
  buildLibraryCatalogTree,
  getModalityBranch,
  summarizeLibraryOverview,
  type CatalogFamilyGroup,
  type CatalogMethodItem,
  type CatalogLibraryId,
} from "./libraryCatalogTree";

const libraries: Array<{
  id: CatalogLibraryId;
  title: string;
  subtitle: string;
  summary: string;
  icon: typeof ScanLine;
}> = [
  {
    id: "ct",
    title: "imaging-lab",
    subtitle: "CT / MRI / 反卷积",
    summary: "三类成像任务共用一份源码与 Python 环境，只需安装一次。",
    icon: ScanLine,
  },
  {
    id: "usct",
    title: "USCT 超声层析",
    subtitle: "超声层析",
    summary: "涵盖直线与弯曲射线走时层析、Born 散射反演与频域全波形反演。",
    icon: Waves,
  },
  {
    id: "eit",
    title: "EIT 电阻抗层析",
    subtitle: "二维电导率重建",
    summary: "在 CPU 上用完整电极或连续边界模型反演实测电压。",
    icon: Zap,
  },
  {
    id: "fttt",
    title: "FTTT 首达走时层析",
    subtitle: "二维声速重建",
    summary: "DIP、INR 与扩散后验采样共享首达走时正演模型。",
    icon: Waves,
  },
];

function computeFamilyOpenMap(
  families: CatalogFamilyGroup[],
  overrides?: Record<string, boolean>,
): Record<string, boolean> {
  const hasActiveOverride =
    overrides !== undefined &&
    families.some((family) => family.name in overrides);
  const map: Record<string, boolean> = {};
  families.forEach((family, index) => {
    map[family.name] = hasActiveOverride
      ? Boolean(overrides[family.name])
      : index === 0;
  });
  return map;
}

function VariantReadiness({ item }: { item: CatalogMethodItem }) {
  const groups = new Map<string, { entry: Json; label: string; variants: string[] }>();
  for (const entry of item.entries) {
    const label = algorithmReadiness(entry);
    const key = JSON.stringify([label, entry.deployment_blockers, entry.python_executable, entry.dependency_install_command]);
    const group = groups.get(key) ?? { entry, label, variants: [] };
    group.variants.push(formatVariantLabel(item.libraryId, entry.variant));
    groups.set(key, group);
  }
  return [...groups.values()].map(({ entry, label, variants }) => (
    <div key={entry.variant}>
      <p className="library-detail-readiness">
        {groups.size > 1 && `${variants.join("、")} · `}{label}
      </p>
      {entry.deployment_blockers?.length > 0 && (
        <p className="library-detail-blocker">{entry.deployment_blockers.join("；")}</p>
      )}
      {entry.missing_dependencies?.length > 0 && (
        <div className="library-detail-deps">
          <p>Python · {entry.python_executable}</p>
          <code>{entry.dependency_install_command}</code>
          <p>补装后重新关联此环境，更新算法状态。</p>
        </div>
      )}
    </div>
  ));
}

export default function LibraryStep({
  environment,
  onChange,
}: {
  environment: Json;
  onChange: () => void;
}) {
  const [catalog, setCatalog] = useState<Json[]>([]);
  const [bindings, setBindings] = useState<Json[]>([]);
  const [jobs, setJobs] = useState<Record<string, Json>>({});
  const [selected, setSelected] = useState<string | null>(null);
  const [modality, setModality] = useState<string>("ct");
  const [catalogOpen, setCatalogOpen] = useState<Record<string, boolean>>({
    ct: false,
    usct: false,
  });
  const [openFamilies, setOpenFamilies] = useState<
    Record<string, Record<string, boolean>>
  >({});
  const [detail, setDetail] = useState<Record<string, string>>({});
  const [mode, setMode] = useState("install");
  const [runtimes, setRuntimes] = useState<Json[]>([]);
  const [sources, setSources] = useState<Json[]>([]);
  const [sourceChoice, setSourceChoice] = useState("release");
  const [environmentMode, setEnvironmentMode] = useState("reuse");
  const [runtimeId, setRuntimeId] = useState("");
  const [pythonVersion, setPythonVersion] = useState("3.12");
  const [device, setDevice] = useState("cpu");
  const [showJob, setShowJob] = useState(false);
  const [logs, setLogs] = useState<Record<string, string>>({});
  const [now, setNow] = useState(Date.now() / 1000);
  const [path, setPath] = useState("");
  const [python, setPython] = useState("");
  const [waveRuntime, setWaveRuntime] = useState<Json>({});
  const [waveRuntimeOpen, setWaveRuntimeOpen] = useState(false);
  const [installWust, setInstallWust] = useState(true);
  const [profile, setProfile] = useState("base");
  const [plan, setPlan] = useState<Json | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [updates, setUpdates] = useState<Record<string, Json>>({});
  const [checkingUpdates, setCheckingUpdates] = useState(false);
  const [updateNotice, setUpdateNotice] = useState("");
  const updateCheckedRef = useRef(false);
  const lock = useRef(false);
  const mounted = useRef(true);
  const setup = useRef<HTMLDivElement>(null);
  const generation = useRef(0);

  const refresh = useCallback(async () => {
    const current = ++generation.current;
    const r = await api("/environments/local/capabilities");
    if (!mounted.current || current !== generation.current) return;
    setCatalog(r.algorithms ?? []);
    setBindings(r.bindings ?? []);
    setRuntimes(r.runtimes ?? []);
    setSources(r.sources ?? []);
    setJobs(
      Object.fromEntries(
        (r.install_jobs ?? []).map((job: Json) => [job.library_id, job]),
      ),
    );
  }, []);

  const checkUpdates = useCallback(async (manual = false) => {
    setCheckingUpdates(true);
    if (manual) setUpdateNotice("");
    try {
      const res = await api("/environments/local/library-updates");
      if (!mounted.current) return;
      const map = (res && typeof res.updates === "object" && res.updates) ? res.updates : {};
      setUpdates(map);
      if (manual) {
        const available = Object.values(map).filter((u: any) => u?.has_update).length;
        const unreachable = Object.values(map).filter((u: any) => u?.status === "unreachable").length;
        setUpdateNotice(
          available > 0
            ? `发现 ${available} 个算法库有上游更新，可直接在卡片中增量更新`
            : unreachable > 0
              ? "部分上游仓库暂不可达，请检查网络或本机代理后重试"
              : "已安装的算法库均为最新上游版本",
        );
      }
    } catch {
      if (manual && mounted.current) {
        setUpdateNotice("检查上游更新失败，请检查网络后重试");
      }
    } finally {
      if (mounted.current) setCheckingUpdates(false);
    }
  }, []);

  useEffect(() => {
    mounted.current = true;
    updateCheckedRef.current = false;
    void refresh()
      .catch((e) => mounted.current && setError(String(e)))
      .finally(() => mounted.current && setLoading(false));
    return () => {
      mounted.current = false;
      generation.current++;
    };
  }, [refresh, environment.environment_id]);

  const hasTrackableBindings = useMemo(
    () =>
      bindings.some(
        (b) =>
          b.status === "ready" &&
          /^[0-9a-fA-F]{7,40}$/.test(String(b.upstream_revision || "")),
      ),
    [bindings],
  );

  useEffect(() => {
    if (loading || !hasTrackableBindings || updateCheckedRef.current) return;
    updateCheckedRef.current = true;
    void checkUpdates(false);
  }, [loading, hasTrackableBindings, checkUpdates]);

  const runningIds = Object.values(jobs)
    .filter((j) => j.status === "running")
    .map((j) => j.id)
    .sort()
    .join(",");

  useEffect(() => {
    if (!runningIds) return;
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    const read = async () => {
      try {
        const results = await Promise.all(
          runningIds.split(",").map((id) => api("/install-jobs/" + id)),
        );
        if (!active) return;
        setJobs((old) => ({
          ...old,
          ...Object.fromEntries(results.map((j: Json) => [j.library_id, j])),
        }));
        if (results.some((j) => j.status !== "running")) {
          setUpdates((old) => {
            const next = { ...old };
            for (const done of results) {
              if (done.status === "completed" && done.mode === "update") {
                delete next[done.library_id];
              }
            }
            return next;
          });
          await refresh();
          onChange();
        }
      } catch (e) {
        if (active) setError(String(e));
      }
      if (active) timer = setTimeout(read, 1600);
    };
    timer = setTimeout(read, 1200);
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [runningIds, refresh, onChange]);

  useEffect(() => {
    if (!runningIds) return;
    const timer = setInterval(() => setNow(Date.now() / 1000), 1000);
    return () => clearInterval(timer);
  }, [runningIds]);

  const trees = useMemo(
    () => ({
      ct: buildLibraryCatalogTree(catalog, "ct"),
      eit: buildLibraryCatalogTree(catalog, "eit"),
      fttt: buildLibraryCatalogTree(catalog, "fttt"),
      usct: buildLibraryCatalogTree(catalog, "usct"),
    }),
    [catalog],
  );

  const act = async (action: () => Promise<void>) => {
    if (lock.current) return;
    lock.current = true;
    setBusy(true);
    setError("");
    try {
      await action();
    } catch (e) {
      if (mounted.current) setError(String(e));
    } finally {
      lock.current = false;
      if (mounted.current) setBusy(false);
    }
  };

  const chooseLibrary = (id: string, view = "configure") => {
    if (busy) return;
    setSelected(id);
    setShowJob(view === "progress");
    setPlan(null);
    setError("");
    setWaveRuntimeOpen(false);
    const binding = bindings.find((item) => item.library_id === id);
    const saved = binding || jobs[id];
    const runtime = runtimes.find(
      (item) => item.python_executable === saved?.python_executable,
    );
    setMode(saved ? "attach" : "install");
    setSourceChoice(saved ? "path" : "release");
    setPath(saved?.source_checkout || saved?.source_path || "");
    setPython(saved?.python_executable || "");
    setRuntimeId(runtime?.id || "");
    setEnvironmentMode(view === "new" ? "new" : "reuse");
    setProfile(saved?.profile || (id === "fttt" ? "neural" : "base"));
    setWaveRuntime({
      ...environment.scientific_runtime,
      ...binding?.external_runtime,
    });
    setInstallWust(true);
    setDevice(
      saved?.target_device ||
        (saved?.profile?.startsWith("cuda") ? "cuda" : "cpu"),
    );
    requestAnimationFrame(() =>
      setup.current?.scrollIntoView({ block: "nearest", behavior: "smooth" }),
    );
  };

  const readLog = (id: string) =>
    act(async () => {
      if (logs[id] !== undefined) {
        setLogs((old) => {
          const next = { ...old };
          delete next[id];
          return next;
        });
        return;
      }
      const receipt = await api("/install-jobs/" + jobs[id].id + "?view=log");
      setLogs((old) => ({ ...old, [id]: receipt.output || "等待日志输出…" }));
      requestAnimationFrame(() =>
        document
          .getElementById(`library-log-${id}`)
          ?.scrollIntoView({ block: "nearest", behavior: "smooth" }),
      );
    });

  const retry = (id: string) =>
    act(async () => {
      const result = await api(
        "/install-plans/" + jobs[id].id + "/retry",
        "POST",
        {},
      );
      setJobs((old) => ({ ...old, [id]: result }));
      if (result.status !== "running") {
        await refresh();
        onChange();
      }
      setLogs((old) => {
        const next = { ...old };
        delete next[id];
        return next;
      });
    });

  const create = () =>
    act(async () => {
      const next = await api("/environments/local/install-plan", "POST", {
        library_id: selected,
        mode,
        profile,
        source_path: path.trim(),
        python_executable: environmentMode === "reuse" ? python.trim() : "",
        environment_mode: environmentMode,
        runtime_id:
          environmentMode === "reuse" ? runtimeId || undefined : undefined,
        python_version: pythonVersion,
        target_device: device,
        external_runtime: selected === "usct" ? waveRuntime : undefined,
        install_wust: selected === "usct" && installWust,
      });
      if (mounted.current) setPlan(next);
    });

  const startIncrementalUpdate = (id: string, targetRevision: string) =>
    act(async () => {
      const binding = bindings.find((item) => item.library_id === id);
      const next = await api("/environments/local/install-plan", "POST", {
        library_id: id,
        mode: "update",
        target_revision: targetRevision,
        profile: binding?.profile || (id === "fttt" ? "neural" : "base"),
      });
      if (!mounted.current) return;
      setSelected(id);
      setShowJob(false);
      setMode("update");
      setEnvironmentMode("reuse");
      setPython(next.python_executable || binding?.python_executable || "");
      setPath(next.source_path || "");
      setProfile(next.profile || binding?.profile || "base");
      setPlan(next);
      requestAnimationFrame(() =>
        setup.current?.scrollIntoView({ block: "nearest", behavior: "smooth" }),
      );
    });

  const toggleFamily = (
    scopeKey: string,
    families: CatalogFamilyGroup[],
    familyName: string,
  ) => {
    setOpenFamilies((old) => {
      const currentMap = computeFamilyOpenMap(families, old[scopeKey]);
      return {
        ...old,
        [scopeKey]: {
          ...currentMap,
          [familyName]: !currentMap[familyName],
        },
      };
    });
  };

  const openFamilyFromOverview = (
    libraryId: CatalogLibraryId,
    scopeKey: string,
    families: CatalogFamilyGroup[],
    targetFamily: string,
  ) => {
    setCatalogOpen((old) => ({ ...old, [libraryId]: true }));
    setOpenFamilies((old) => {
      const nextScope: Record<string, boolean> = {};
      for (const family of families) {
        nextScope[family.name] = family.name === targetFamily;
      }
      return { ...old, [scopeKey]: nextScope };
    });
  };

  const job = selected ? jobs[selected] : undefined;
  const currentState = libraryState(
    job,
    bindings.find((b) => b.library_id === selected),
    now,
  );
  const availableRuntimes = runtimes.filter((r) => r.library_id === selected);
  const availableSources = sources.filter((r) => r.library_id === selected);

  return (
    <div className="setup-library-content">
      {loading ? (
        <div className="setup-loading">
          <LoaderCircle size={18} className="spinner" aria-hidden="true" />
          <span>正在读取算法目录与环境状态…</span>
        </div>
      ) : (
        <div className="library-cards">
          {libraries.map((library) => {
            const tree = trees[library.id];
            const activeModality = library.id === "ct" ? modality : library.id;
            const activeBranch = getModalityBranch(tree, activeModality);
            const entries = activeBranch?.entries ?? [];
            const families = activeBranch?.families ?? [];
            const items = activeBranch?.items ?? [];
            const count = tree.totalAlgorithmCount;
            const overview = summarizeLibraryOverview(tree, activeModality);
            const catalogEntry =
              entries.find((entry) => catalogDetailMessage(entry)) ??
              entries[0] ??
              tree.entries.find((entry) => catalogDetailMessage(entry)) ??
              tree.entries[0];
            const catalogMessage = catalogDetailMessage(catalogEntry);
            const countLabel = catalogMessage ? "种索引方法" : "种方法";
            const bound = bindings.find(
              (item) => item.library_id === library.id,
            );
            const task = jobs[library.id];
            const state = libraryState(task, bound, now);
            const installHint = firstInstallHint(task);
            const running = state.status === "running";
            const sourceReady =
              Boolean(bound) ||
              [
                "prepare_python",
                "create_environment",
                "install_dependencies",
                "verify_dependencies",
                "discover_algorithms",
                "generate_catalog",
                "check_device",
                "completed",
              ].includes(task?.phase);
            const repo = libraryRepositories[library.id];
            const isCatalogOpen = Boolean(catalogOpen[library.id]);
            const scopeKey = `${library.id}:${activeModality}`;
            const familyOpenMap = computeFamilyOpenMap(
              families,
              openFamilies[scopeKey],
            );
            const activeItem = items.find(
              (item) => item.key === detail[library.id],
            );

            return (
              <article
                key={library.id}
                className={`library-card is-${state.status} ${selected === library.id ? "is-selected" : ""}`}
              >
                <header className="onboarding-library-heading">
                  <span className="onboarding-library-icon">
                    <library.icon
                      size={19}
                      strokeWidth={1.8}
                      aria-hidden="true"
                    />
                  </span>
                  <div>
                    <h3>{library.title}</h3>
                    <p>
                      {library.subtitle}
                      {count > 0 && ` · ${count} ${countLabel}`}
                      {library.id === "usct" &&
                        entries.length > 0 &&
                        ` · ${entries.length} 个物理变体`}
                    </p>
                  </div>
                  <a
                    className="onboarding-repository"
                    href={repo.url}
                    target="_blank"
                    rel="noreferrer"
                    aria-label={`在 GitHub 查看 ${repo.name} 源代码`}
                    title={repo.shortUrl}
                  >
                    <GitBranch size={15} aria-hidden="true" />
                    <ExternalLink size={11} aria-hidden="true" />
                  </a>
                </header>

                <div className="library-action-bar">
                  <div className="library-action-top">
                    <div className="library-binding-facts" role="status">
                      <span className={sourceReady ? "is-positive" : undefined}>
                        {sourceReady ? (
                          <Check size={12} aria-hidden="true" />
                        ) : (
                          <GitBranch size={12} aria-hidden="true" />
                        )}
                        {sourceReady ? "源码已获取" : "源码待获取"}
                      </span>
                      {state.status !== "ready" && (
                        <span>环境待验证</span>
                      )}
                      {bound?.runtime?.python_version && (
                        <span className="library-runtime-label">
                          Python {bound.runtime.python_version} ·{" "}
                          {bound.target_device === "cuda" ? "GPU" : "CPU"}
                        </span>
                      )}
                    </div>
                  </div>

                  <div className="library-top-actions">
                    <button
                      type="button"
                      className="text-link library-manage-link"
                      disabled={busy || running}
                      onClick={() => chooseLibrary(library.id)}
                    >
                      <FolderOpen size={13} aria-hidden="true" />
                      {bound ? "管理源码与环境" : "关联已有环境"}
                    </button>
                    {state.status === "ready" ? (
                      <span className="library-ready">
                        <CheckCircle2 size={15} aria-hidden="true" />
                        环境已验证
                      </span>
                    ) : state.status === "failed" ||
                      state.status === "cancelled" ? (
                      <span className="library-status-pill is-danger">
                        {state.label}
                      </span>
                    ) : (
                      <button
                        type="button"
                        className={`secondary library-primary-btn${running ? "" : " is-accent"}`}
                        disabled={busy}
                        onClick={() =>
                          chooseLibrary(
                            library.id,
                            running ? "progress" : "new",
                          )
                        }
                      >
                        {running ? (
                          <LoaderCircle
                            size={13}
                            className="spinner"
                            aria-hidden="true"
                          />
                        ) : (
                          <Download size={13} aria-hidden="true" />
                        )}
                        {running ? "查看进度" : "新建环境"}
                      </button>
                    )}
                  </div>

                  {running && (
                    <div className="library-running-row" role="status">
                      <LoaderCircle
                        size={13}
                        className="spinner"
                        aria-hidden="true"
                      />
                      <strong>{state.detail}</strong>
                    </div>
                  )}
                  {installHint && <p className="library-shared-note">{installHint}</p>}

                  {!running && bound && updates[library.id]?.has_update && (
                    <div className="library-update-banner" role="status">
                      <div className="library-update-copy">
                        <strong>
                          <ArrowUpCircle size={14} aria-hidden="true" />
                          发现上游算法库更新（{String(updates[library.id].latest_revision || "").slice(0, 7)}）
                        </strong>
                        <span>
                          {updates[library.id].latest_message
                            ? `${updates[library.id].latest_message} · `
                            : ""}
                          复用现有 Python 环境，仅拉取新版源码并按需补装新增依赖
                        </span>
                      </div>
                      <button
                        type="button"
                        className="secondary library-update-btn"
                        disabled={busy}
                        onClick={() =>
                          void startIncrementalUpdate(
                            library.id,
                            String(updates[library.id].latest_revision || ""),
                          )
                        }
                      >
                        <RefreshCw size={12} aria-hidden="true" />
                        增量更新
                      </button>
                    </div>
                  )}

                  {!running &&
                    task?.mode === "update" &&
                    task?.status === "completed" &&
                    task?.update_summary &&
                    !updates[library.id]?.has_update && (
                      <p className="library-update-receipt" role="status">
                        <Check size={12} aria-hidden="true" />
                        <span>
                          已复用现有环境完成增量更新
                          {task.update_summary.added_algorithms?.length > 0
                            ? ` · 新增 ${task.update_summary.added_algorithms.length} 种算法（${task.update_summary.added_algorithms.slice(0, 3).join("、")}${task.update_summary.added_algorithms.length > 3 ? " 等" : ""}）`
                            : ""}
                          {task.update_summary.installed_packages?.length > 0
                            ? ` · 补装 ${task.update_summary.installed_packages.length} 项依赖`
                            : " · 现有依赖满足要求，未重复安装包"}
                        </span>
                      </p>
                    )}

                  {(state.status === "failed" ||
                    state.status === "cancelled") && (
                    <div className="library-install-error">
                      <strong>
                        <CircleAlert size={14} aria-hidden="true" />
                        {state.detail}
                      </strong>
                      <p>{state.error}</p>
                      <div className="library-status-actions">
                        <button
                          type="button"
                          className="text-link"
                          disabled={busy}
                          onClick={() => void readLog(library.id)}
                        >
                          <Terminal size={13} aria-hidden="true" />
                          查看日志
                        </button>
                        <button
                          type="button"
                          className="secondary"
                          disabled={busy}
                          onClick={() => void retry(library.id)}
                        >
                          <RefreshCw size={13} aria-hidden="true" />
                          重试
                        </button>
                      </div>
                    </div>
                  )}

                  {logs[library.id] !== undefined && (
                    <pre
                      id={`library-log-${library.id}`}
                      className="library-log"
                    >
                      {logs[library.id]}
                    </pre>
                  )}
                </div>

                <p className="library-shared-note">{library.summary}</p>

                {catalogMessage ? (
                  <p className="onboarding-catalog-status" role="status">
                    {catalogMessage}
                  </p>
                ) : (
                  catalogEntry?.detail_available === true && (
                    <p
                      className="onboarding-catalog-status is-verified"
                      role="status"
                    >
                      已读取当前版本的详细目录；运行条件仍需按数据与设备核验。
                    </p>
                  )
                )}

                {library.id === "ct" && count > 0 && (
                  <div
                    className="library-modality-options"
                    role="group"
                    aria-label="浏览成像算法"
                  >
                    {overview.modalityBadges.map((badge) => (
                      <button
                        key={badge.id}
                        type="button"
                        aria-pressed={modality === badge.id}
                        onClick={() => {
                          setModality(badge.id);
                          setDetail((old) => ({ ...old, ct: "" }));
                          setCatalogOpen((old) => ({ ...old, ct: true }));
                        }}
                      >
                        {badge.label} <span>{badge.algorithmCount}</span>
                      </button>
                    ))}
                  </div>
                )}

                {!isCatalogOpen && overview.familyHighlights.length > 0 && (
                  library.id === "ct" ? (
                    <div
                      className="library-overview-families"
                      aria-label="主要方法族概览"
                    >
                      {overview.familyHighlights.map((family) => (
                        <button
                          key={family.id}
                          type="button"
                          className="library-overview-pill"
                          onClick={() =>
                            openFamilyFromOverview(
                              "ct",
                              scopeKey,
                              families,
                              family.name,
                            )
                          }
                        >
                          <span>{family.name}</span>
                          <small>{family.itemCount}</small>
                        </button>
                      ))}
                    </div>
                  ) : (
                    <div
                      className="library-usct-overview"
                      data-count={overview.familyHighlights.length}
                      aria-label={`${library.id.toUpperCase()} 物理方法类别`}
                    >
                      {overview.familyHighlights.map((family) => (
                        <button
                          key={family.id}
                          type="button"
                          className="library-usct-tile"
                          onClick={() =>
                            openFamilyFromOverview(
                              library.id,
                              scopeKey,
                              families,
                              family.name,
                            )
                          }
                        >
                          <span>{family.name}</span>
                          <small>{family.itemCount}</small>
                        </button>
                      ))}
                    </div>
                  )
                )}

                {count === 0 ? (
                  <p className="onboarding-catalog-empty">
                    {bound
                      ? "当前版本未返回此类方法；可重新读取状态或检查源码与环境。"
                      : "安装或关联算法库后，读取当前版本的方法与参数。"}
                  </p>
                ) : (
                  <Disclosure
                    id={`library-catalog-${library.id}`}
                    className="library-catalog-disclosure"
                    open={isCatalogOpen}
                    onOpenChange={(next) => {
                      setCatalogOpen((old) => ({ ...old, [library.id]: next }));
                      if (!next) {
                        setDetail((old) => ({ ...old, [library.id]: "" }));
                      }
                    }}
                    triggerClassName="library-catalog-toggle"
                    panelClassName="library-catalog-panel"
                    trigger={
                      <>
                        <ChevronRight
                          size={14}
                          className={`ui-disclosure-chevron${isCatalogOpen ? " is-open" : ""}`}
                          aria-hidden="true"
                        />
                        <span className="library-catalog-toggle-label">
                          {isCatalogOpen
                            ? "收起算法目录"
                            : `浏览算法目录 (${count} 种)`}
                        </span>
                        <span className="library-catalog-toggle-meta">
                          {isCatalogOpen
                            ? `${activeBranch?.label ?? ""} · ${families.length} 类`
                            : `${families.length} 类方法`}
                        </span>
                      </>
                    }
                  >
                    <div className="library-catalog-body">
                      {families.length > 0 ? (
                        <div className="library-family-list">
                          {families.map((family) => {
                            const familyOpen = Boolean(
                              familyOpenMap[family.name],
                            );
                            return (
                              <Disclosure
                                key={family.id}
                                className="library-family-item"
                                open={familyOpen}
                                onOpenChange={() =>
                                  toggleFamily(scopeKey, families, family.name)
                                }
                                triggerClassName="library-family-trigger"
                                trigger={
                                  <>
                                    <ChevronRight
                                      size={13}
                                      className={`ui-disclosure-chevron${familyOpen ? " is-open" : ""}`}
                                      aria-hidden="true"
                                    />
                                    <span className="library-family-name">
                                      {family.name}
                                    </span>
                                    <span className="library-family-count">
                                      {family.items.length}
                                    </span>
                                  </>
                                }
                              >
                                <div className="onboarding-method-chips">
                                  {family.items.map((item) => (
                                    <button
                                      type="button"
                                      key={item.key}
                                      className={`onboarding-algorithm-chip ${detail[library.id] === item.key ? "is-selected" : ""}`}
                                      title={item.english}
                                      aria-expanded={
                                        detail[library.id] === item.key
                                      }
                                      aria-controls={`method-detail-${library.id}`}
                                      onClick={() =>
                                        setDetail((old) => ({
                                          ...old,
                                          [library.id]:
                                            old[library.id] === item.key
                                              ? ""
                                              : item.key,
                                        }))
                                      }
                                    >
                                      <span className="onboarding-algorithm-chip-copy">
                                        <strong className="onboarding-algorithm-chip-short">
                                          {item.shortName}
                                        </strong>
                                        {item.subtitleZh && (
                                          <span className="onboarding-algorithm-chip-sub">
                                            {item.subtitleZh}
                                          </span>
                                        )}
                                      </span>
                                      {item.variantLabels.length > 1 && (
                                        <span className="onboarding-algorithm-chip-variant">
                                          {item.variantLabels.length} 变体
                                        </span>
                                      )}
                                    </button>
                                  ))}
                                </div>
                              </Disclosure>
                            );
                          })}
                        </div>
                      ) : (
                        <p className="onboarding-catalog-empty">
                          {bound
                            ? "当前版本未返回此类方法；可重新读取状态或检查源码与环境。"
                            : "安装或关联算法库后，读取当前版本的方法与参数。"}
                        </p>
                      )}

                      {activeItem && (
                        <div
                          id={`method-detail-${library.id}`}
                          className="onboarding-method-detail onboarding-disclosure"
                          role="region"
                          aria-label="算法说明"
                        >
                          <div className="library-detail-heading">
                            <div className="library-detail-title">
                              <strong className="library-detail-short">
                                {activeItem.shortName}
                              </strong>
                              {activeItem.subtitleZh && (
                                <span className="library-detail-sub">
                                  {activeItem.subtitleZh}
                                </span>
                              )}
                            </div>
                            {activeItem.english &&
                              activeItem.english !== activeItem.shortName && (
                                <span className="library-detail-english">
                                  {activeItem.english}
                                </span>
                              )}
                          </div>
                          {activeItem.variantLabels.length > 0 && (
                            <div className="library-detail-variants">
                              <span className="library-detail-variants-label">
                                {variantGroupLabel(activeItem.libraryId)}
                              </span>
                              <div className="library-detail-variant-pills">
                                {activeItem.variantLabels.map((vLabel) => (
                                  <span
                                    key={vLabel}
                                    className="library-detail-variant-pill"
                                  >
                                    {vLabel}
                                  </span>
                                ))}
                              </div>
                            </div>
                          )}
                          <p>
                            {activeItem.libraryId === "usct" &&
                            activeItem.algorithmId === "born"
                              ? "WKB 与 Full-Green 各包含固定背景、重线性化两种模式，共四个物理变体。"
                              : activeItem.entry.description ||
                                algorithmDescription(
                                  activeItem.libraryId,
                                  activeItem.algorithmId,
                                )}
                          </p>
                          <VariantReadiness item={activeItem} />
                        </div>
                      )}
                    </div>
                  </Disclosure>
                )}
              </article>
            );
          })}
        </div>
      )}

      {!loading && (
        <div className="onboarding-catalog-tools">
          <div className="onboarding-catalog-tool-actions">
            <button
              type="button"
              className="text-link"
              disabled={busy}
              onClick={() => void act(refresh)}
            >
              {busy ? (
                <LoaderCircle size={13} className="spinner" aria-hidden="true" />
              ) : (
                <RefreshCw size={13} aria-hidden="true" />
              )}
              重新读取状态
            </button>
            {hasTrackableBindings && (
              <button
                type="button"
                className="text-link"
                disabled={busy || checkingUpdates}
                onClick={() => void checkUpdates(true)}
              >
                {checkingUpdates ? (
                  <LoaderCircle size={13} className="spinner" aria-hidden="true" />
                ) : (
                  <ArrowUpCircle size={13} aria-hidden="true" />
                )}
                检查算法库更新
              </button>
            )}
          </div>
          <span>
            {updateNotice || "目录随安装或增量更新自动刷新；按需展开方法族查看算法说明"}
          </span>
        </div>
      )}

      {selected && (
        <div className="library-prepare onboarding-disclosure" ref={setup}>
          <header className="library-prepare-header">
            <div>
              <p className="onboarding-prepare-host">
                {environment.display_name || "当前工作空间"}
              </p>
              <h3>
                {libraryRepositories[selected].name} · 源码与运行环境
              </h3>
            </div>
            <div className="library-prepare-header-actions">
              {libraryRepositories[selected] && (
                <a
                  className="library-github-pill"
                  href={libraryRepositories[selected].url}
                  target="_blank"
                  rel="noreferrer"
                >
                  <GitBranch size={12} aria-hidden="true" />
                  <span>{libraryRepositories[selected].shortUrl}</span>
                  <ExternalLink size={11} aria-hidden="true" />
                </a>
              )}
              <button
                type="button"
                className="icon-button library-prepare-close"
                disabled={busy}
                aria-label="收起环境配置面板"
                onClick={() => {
                  setSelected(null);
                  setPlan(null);
                }}
              >
                <X size={15} aria-hidden="true" />
              </button>
            </div>
          </header>

          {!showJob && (
            <>
              <div className="library-config-sections">
                <section>
                  <h4>
                    <GitBranch size={15} aria-hidden="true" />
                    算法源码
                  </h4>
                  <label className="setup-field">
                    <span>源码版本</span>
                    <Select
                      aria-label="源码版本"
                      value={sourceChoice}
                      disabled={busy}
                      options={[
                        { value: "release", label: "发行版本" },
                        ...availableSources.map((source, index) => ({
                          value: source.id,
                          label: `已保存版本 ${index + 1}`,
                          description: new Date(
                            source.updated * 1000,
                          ).toLocaleString(),
                        })),
                        { value: "path", label: "已有源码目录" },
                      ]}
                      onValueChange={(value) => {
                        setSourceChoice(value);
                        setPlan(null);
                        setMode(value === "release" ? "install" : "attach");
                        setPath(
                          availableSources.find((s) => s.id === value)
                            ?.source_path || "",
                        );
                      }}
                    />
                  </label>
                  {mode === "attach" && (
                    <label className="setup-field">
                      <span>
                        源码目录 · {environment.display_name || "当前宿主"}
                      </span>
                      <input
                        name="library-source-path"
                        value={path}
                        disabled={busy || sourceChoice !== "path"}
                        spellCheck={false}
                        onChange={(e) => {
                          setPath(e.target.value);
                          setPlan(null);
                        }}
                        placeholder="选择此宿主上的算法源码目录"
                      />
                    </label>
                  )}
                </section>
                <section>
                  <h4>
                    <FolderOpen size={15} aria-hidden="true" />
                    运行环境
                  </h4>
                  <div
                    className="setup-segmented"
                    role="group"
                    aria-label="运行环境方式"
                  >
                    <button
                      type="button"
                      aria-pressed={environmentMode === "reuse"}
                      disabled={busy}
                      onClick={() => {
                        setEnvironmentMode("reuse");
                        setPlan(null);
                      }}
                    >
                      复用已有环境
                    </button>
                    <button
                      type="button"
                      aria-pressed={environmentMode === "new"}
                      disabled={busy}
                      onClick={() => {
                        setEnvironmentMode("new");
                        setPlan(null);
                      }}
                    >
                      新建独立环境
                    </button>
                  </div>
                  {environmentMode === "reuse" ? (
                    <>
                      {availableRuntimes.length > 0 && (
                        <label className="setup-field">
                          <span>已关联环境</span>
                          <Select
                            aria-label="已关联环境"
                            value={runtimeId}
                            disabled={busy}
                            options={[
                              ...availableRuntimes.map((r, index) => ({
                                value: r.id,
                                label: `${libraryRepositories[selected].name} · ${r.profile === "base" ? "基础环境" : r.profile} ${index + 1}${r.python_version ? " · Python " + r.python_version : ""}`,
                                description: r.python_executable,
                              })),
                              { value: "", label: "其他 Python 解释器" },
                            ]}
                            onValueChange={(value) => {
                              const runtime = availableRuntimes.find(
                                (r) => r.id === value,
                              );
                              setRuntimeId(value);
                              setPython(runtime?.python_executable || "");
                              setProfile(runtime?.profile || (selected === "fttt" ? "neural" : "base"));
                              setDevice(
                                runtime?.profile?.startsWith("cuda")
                                  ? "cuda"
                                  : "cpu",
                              );
                              setPlan(null);
                            }}
                          />
                        </label>
                      )}
                      <label className="setup-field">
                        <span>Python 解释器</span>
                        <input
                          name="library-python-path"
                          value={python}
                          disabled={busy}
                          spellCheck={false}
                          onChange={(e) => {
                            setPython(e.target.value);
                            setRuntimeId("");
                            setPlan(null);
                          }}
                          placeholder={
                            `例如 /opt/envs/${libraryRepositories[selected].name}/bin/python`
                          }
                        />
                      </label>
                    </>
                  ) : (
                    <label className="setup-field">
                      <span>Python 版本</span>
                      <Select
                        value={pythonVersion}
                        aria-label="Python 版本"
                        disabled={busy}
                        onValueChange={(value) => {
                          setPythonVersion(value);
                          setPlan(null);
                        }}
                        options={["3.10", "3.11", "3.12", "3.13"].map(
                          (value) => ({
                            value,
                            label:
                              "Python " +
                              value +
                              (value === "3.12" ? " · 推荐" : ""),
                          }),
                        )}
                      />
                    </label>
                  )}
                  {selected === "ct" && (
                    <p className="library-shared-note">
                      推荐使用独立 Python 3.12 环境。上游验收记录来自 Windows CPU；本机设备、可选依赖与权重仍需分别检查。
                    </p>
                  )}
                  {selected === "usct" && (
                    <Disclosure
                      id="setup-wave-runtime"
                      className="setup-wave-runtime"
                      open={waveRuntimeOpen}
                      onOpenChange={setWaveRuntimeOpen}
                      triggerClassName="setup-wave-runtime-trigger"
                      trigger={
                        <>
                          <ChevronRight
                            size={13}
                            className={`ui-disclosure-chevron${waveRuntimeOpen ? " is-open" : ""}`}
                            aria-hidden="true"
                          />
                          <span>波形运行时 · k-Wave / WUST</span>
                          <small>可选</small>
                        </>
                      }
                    >
                      <div className="setup-wave-runtime-body">
                        {[
                          [
                            "matlab_executable",
                            "MATLAB 可执行文件",
                            "/usr/local/MATLAB/R2021b/bin/matlab",
                          ],
                          ["kwave_path", "k-Wave 目录", "/home/user/k-Wave"],
                          ["runtime_root", "WUST 目录", "留空以获取配套版本"],
                        ].map(([key, label, placeholder]) => (
                          <label className="setup-field" key={key}>
                            <span>{label}</span>
                            <input
                              value={waveRuntime[key] || ""}
                              placeholder={placeholder}
                              disabled={busy}
                              onChange={(event) => {
                                setWaveRuntime({
                                  ...waveRuntime,
                                  [key]: event.target.value.trim(),
                                });
                                setPlan(null);
                              }}
                            />
                          </label>
                        ))}
                        {!waveRuntime.runtime_root && (
                          <label className="setup-check">
                            <input
                              type="checkbox"
                              checked={installWust}
                              disabled={busy}
                              onChange={(event) => {
                                setInstallWust(event.target.checked);
                                setPlan(null);
                              }}
                            />
                            <span>获取配套 WUST 运行时</span>
                          </label>
                        )}
                      </div>
                    </Disclosure>
                  )}
                  <div className="setup-fields compact-two-col">
                    {(selected === "usct" || selected === "ct") && (
                      <label className="setup-field">
                        <span>依赖配置</span>
                        <Select
                          aria-label="依赖配置"
                          value={profile}
                          disabled={busy}
                          onValueChange={(value) => {
                            setProfile(value);
                            setDevice(
                              selected === "usct" || value === "nasn"
                                ? value === "base"
                                  ? "cpu"
                                  : "cuda"
                                : "cpu",
                            );
                            setPlan(null);
                          }}
                          options={
                            selected === "ct"
                              ? [
                                  { value: "base", label: "PyTorch · 基础依赖" },
                                  {
                                    value: "diffusion",
                                    label: "扩散模型 · 本地权重",
                                  },
                                  {
                                    value: "nasn",
                                    label: "NaSn · CUDA 运行依赖",
                                  },
                                ]
                              : [
                                  { value: "base", label: "NumPy / SciPy" },
                                  { value: "cuda11", label: "CuPy · CUDA 11" },
                                  { value: "cuda12", label: "CuPy · CUDA 12" },
                                ]
                          }
                        />
                      </label>
                    )}
                    <label className="setup-field">
                      <span>目标设备</span>
                      <Select
                        aria-label="目标设备"
                        value={device}
                        disabled={busy || selected === "eit" || (profile !== "base" && profile !== "neural")}
                        onValueChange={(value) => {
                          setDevice(value);
                          setPlan(null);
                        }}
                        options={[
                          { value: "cpu", label: "CPU" },
                          ...(selected === "eit" ? [] : [{ value: "cuda", label: "CUDA GPU" }]),
                        ]}
                      />
                    </label>
                  </div>
                </section>
              </div>
              {!plan ? (
                <div className="library-prepare-footer">
                  <button
                    type="button"
                    className="text-link"
                    disabled={busy}
                    onClick={() => {
                      setSelected(null);
                      setPlan(null);
                    }}
                  >
                    取消
                  </button>
                  <button
                    type="button"
                    className="primary"
                    disabled={
                      busy ||
                      (mode === "attach" && !path.trim()) ||
                      (environmentMode === "reuse" && !python.trim())
                    }
                    onClick={() => void create()}
                  >
                    {busy ? (
                      <LoaderCircle
                        size={15}
                        className="spinner"
                        aria-hidden="true"
                      />
                    ) : (
                      <ArrowRight size={15} aria-hidden="true" />
                    )}
                    检查配置
                  </button>
                </div>
              ) : (
                <div className="setup-plan">
                  <dl className="library-plan-paths">
                    <div>
                      <dt>宿主</dt>
                      <dd>{environment.display_name || "当前工作空间"}</dd>
                    </div>
                    <div>
                      <dt>源码</dt>
                      <dd>{plan.source_path}</dd>
                    </div>
                    <div>
                      <dt>
                        {plan.environment_mode === "reuse"
                          ? "复用解释器"
                          : "新建环境"}
                      </dt>
                      <dd>
                        {plan.environment_mode === "reuse"
                          ? plan.python_executable
                          : plan.environment_path}
                      </dd>
                    </div>
                  </dl>
                  <div className="library-plan-phases">
                    {(plan.operations ?? []).map((op: string) => (
                      <span key={op}>{installPhases[op] || op}</span>
                    ))}
                  </div>
                  <div className="setup-actions">
                    <button
                      type="button"
                      className="secondary"
                      disabled={busy}
                      onClick={() => setPlan(null)}
                    >
                      返回修改
                    </button>
                    <button
                      type="button"
                      className="primary"
                      disabled={busy}
                      onClick={() =>
                        void act(async () => {
                          const result = await api(
                            "/install-plans/" + plan.id + "/confirm",
                            "POST",
                            {},
                          );
                          setJobs((old) => ({ ...old, [selected]: result }));
                          setShowJob(true);
                          if (result.status !== "running") {
                            await refresh();
                            onChange();
                          }
                        })
                      }
                    >
                      {busy && (
                        <LoaderCircle
                          size={14}
                          className="spinner"
                          aria-hidden="true"
                        />
                      )}
                      {plan.mode === "update"
                        ? "确认增量更新"
                        : environmentMode === "reuse"
                          ? "确认并验证"
                          : "确认并安装"}
                    </button>
                  </div>
                </div>
              )}
            </>
          )}
          {showJob && job && (
            <div className="setup-job">
              <strong className="library-job-heading">
                {currentState.status === "running" ? (
                  <LoaderCircle
                    size={16}
                    className="spinner"
                    aria-hidden="true"
                  />
                ) : currentState.status === "ready" ? (
                  <CheckCircle2 size={16} aria-hidden="true" />
                ) : (
                  <CircleAlert size={16} aria-hidden="true" />
                )}
                {currentState.detail}
              </strong>
              {currentState.error && (
                <p className="library-job-error">{currentState.error}</p>
              )}
              <div className="setup-actions">
                <button
                  type="button"
                  className="text-link"
                  disabled={busy}
                  onClick={() => void readLog(selected)}
                >
                  <Terminal size={14} aria-hidden="true" />
                  查看日志
                </button>
                {job.status === "running" ? (
                  <button
                    type="button"
                    className="secondary"
                    disabled={busy}
                    onClick={() =>
                      void act(async () => {
                        const result = await api(
                          "/install-plans/" + job.id + "/cancel",
                          "POST",
                          {},
                        );
                        setJobs((old) => ({ ...old, [selected]: result }));
                      })
                    }
                  >
                    取消安装
                  </button>
                ) : (
                  <button
                    type="button"
                    className="secondary"
                    onClick={() => setShowJob(false)}
                  >
                    管理源码与环境
                  </button>
                )}
              </div>
            </div>
          )}
        </div>
      )}

      {error && (
        <div className="setup-error" role="alert">
          <p>{error}</p>
          <button
            type="button"
            className="text-link"
            onClick={() => void act(refresh)}
          >
            <RefreshCw size={13} aria-hidden="true" />
            重新读取状态
          </button>
        </div>
      )}
    </div>
  );
}
