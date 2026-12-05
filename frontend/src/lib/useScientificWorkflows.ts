import { useCallback, useEffect, useRef, useState } from "react";
import { api, type Json } from "./api";
import { isActiveWorkflow } from "./workflowState";

type State = {
  drafts: Json[];
  flows: Json[];
  loading: boolean;
  stale: boolean;
  error: string;
  updated: number | null;
};
const empty: State = {
  drafts: [],
  flows: [],
  loading: true,
  stale: false,
  error: "",
  updated: null,
};

function mergeAssetRevisions(previous: Json[], incoming: Json[]) {
  const byId = new Map(previous.map(asset => [asset.id, asset]));
  return incoming.map(asset => {
    const local = byId.get(asset.id);
    return local && local.revision > asset.revision ? local : asset;
  });
}

/** One controller per conversation. No card starts its own lifecycle poller. */
export default function useScientificWorkflows(
  sid: string | null,
  projectId: string | null,
  proposalSignal: string,
) {
  const [state, setState] = useState<State>(empty);
  const [numerics, setNumerics] = useState<Record<string, Json>>({});
  const [catalog, setCatalog] = useState<Json[]>([]);
  const [environment, setEnvironment] = useState<Json | null>(null);
  const [assets, setAssets] = useState<Json[]>([]);
  const [catalogError, setCatalogError] = useState("");
  const identity = useRef(sid);
  identity.current = sid;
  const projectRef = useRef(projectId);
  projectRef.current = projectId;
  const sequence = useRef(0);
  const requests = useRef(new Set<AbortController>());
  const current = useRef(state);
  current.current = state;
  const refresh = useCallback(async () => {
    if (!sid) {
      const idle: State = { ...empty, loading: false };
      current.current = idle;
      setState(idle);
      return;
    }
    const activeProjectId = projectRef.current;
    const request = ++sequence.current;
    const controller = new AbortController();
    requests.current.add(controller);
    try {
      const [drafts, summaries, datasets] = await Promise.all([
        api<Json[]>(
          `/workflow-drafts?session_id=${encodeURIComponent(sid)}`,
          "GET",
          undefined,
          controller.signal,
        ),
        api<Json[]>(
          `/workflows?session_id=${encodeURIComponent(sid)}`,
          "GET",
          undefined,
          controller.signal,
        ),
        activeProjectId
          ? api(
              `/catalog/datasets?project_id=${encodeURIComponent(activeProjectId)}`,
              "GET",
              undefined,
              controller.signal,
            )
          : Promise.resolve({ datasets: [] }),
      ]);
      const known = new Map(
        current.current.flows.map((flow) => [flow.id, flow]),
      );
      const flows = await Promise.all(
        summaries.map((summary) => {
          const old = known.get(summary.id);
          return old?.plan && old.revision === summary.revision
            ? old
            : api<Json>(
                `/workflows/${encodeURIComponent(summary.id)}`,
                "GET",
                undefined,
                controller.signal,
              );
        }),
      );
      if (
        identity.current !== sid ||
        request !== sequence.current ||
        controller.signal.aborted
      )
        return;
      const next = {
        drafts,
        flows,
        loading: false,
        stale: false,
        error: "",
        updated: Date.now(),
      };
      current.current = next;
      setState(next);
      if (activeProjectId) {
        setAssets(old => mergeAssetRevisions(old, datasets.datasets ?? []));
      }
    } catch (error) {
      if (
        controller.signal.aborted ||
        identity.current !== sid ||
        request !== sequence.current
      )
        return;
      setState((old) => ({
        ...old,
        loading: false,
        stale: true,
        error: String(error),
      }));
    } finally {
      requests.current.delete(controller);
    }
  }, [sid]);
  const refreshCapabilities = useCallback(async () => {
    if (!sid) return;
    const activeProjectId = projectRef.current;
    const controller = new AbortController();
    requests.current.add(controller);
    try {
      const [capabilities, datasets, environments] = await Promise.all([
        api("/catalog/algorithms", "GET", undefined, controller.signal),
        activeProjectId
          ? api(
              `/catalog/datasets?project_id=${encodeURIComponent(activeProjectId)}`,
              "GET",
              undefined,
              controller.signal,
            )
          : Promise.resolve({ datasets: [] }),
        api("/environments", "GET", undefined, controller.signal),
      ]);
      if (identity.current === sid && !controller.signal.aborted) {
        setCatalog(capabilities.algorithms);
        if (activeProjectId) {
          setAssets(old => mergeAssetRevisions(old, datasets.datasets ?? []));
        }
        setEnvironment(environments.current);
        setCatalogError("");
      }
    } catch (error) {
      if (!controller.signal.aborted && identity.current === sid)
        setCatalogError(String(error));
    } finally {
      requests.current.delete(controller);
    }
  }, [sid]);
  useEffect(() => {
    if (!sid || !projectId) return;
    const controller = new AbortController();
    requests.current.add(controller);
    api(`/catalog/datasets?project_id=${encodeURIComponent(projectId)}`, "GET", undefined, controller.signal)
      .then((datasets) => {
        if (!controller.signal.aborted && projectRef.current === projectId) {
          setAssets((old) => mergeAssetRevisions(old, datasets.datasets ?? []));
        }
      })
      .catch(() => {})
      .finally(() => requests.current.delete(controller));
    return () => controller.abort();
  }, [sid, projectId]);
  useEffect(() => {
    const reset: State = sid ? empty : { ...empty, loading: false };
    current.current = reset;
    setState(reset);
    setNumerics({});
    setCatalog([]);
    setAssets([]);
    setEnvironment(null);
    setCatalogError("");
    if (!sid) return;
    void refresh();
    void refreshCapabilities();
    const capabilitiesChanged = () => {
      void refreshCapabilities();
    };
    window.addEventListener(
      "cira:capabilities-changed",
      capabilitiesChanged,
    );
    return () => {
      sequence.current++;
      requests.current.forEach((request) => request.abort());
      requests.current.clear();
      window.removeEventListener(
        "cira:capabilities-changed",
        capabilitiesChanged,
      );
    };
  }, [sid, refresh, refreshCapabilities]);
  useEffect(() => {
    if (proposalSignal) void refresh();
  }, [proposalSignal, refresh]);
  const active = state.flows.some(isActiveWorkflow);
  useEffect(() => {
    if (!active && !state.stale) return;
    const timer = setTimeout(
      () => {
        if (document.visibilityState !== "hidden") void refresh();
      },
      state.stale ? 5000 : 2500,
    );
    return () => clearTimeout(timer);
  }, [active, state, refresh]);
  useEffect(() => {
    const resume = () => {
      if (document.visibilityState === "visible") void refresh();
    };
    document.addEventListener("visibilitychange", resume);
    return () => document.removeEventListener("visibilitychange", resume);
  }, [refresh]);
  const numericalKey = state.flows
    .map((flow) => `${flow.id}:${flow.status}`)
    .join("|");
  useEffect(() => {
    if (!numericalKey) return;
    const abort = new AbortController();
    const finished = new Set<string>();
    let timer: ReturnType<typeof setTimeout>;
    let polling = false;
    const poll = async () => {
      if (polling || document.visibilityState === "hidden") return;
      polling = true;
      await Promise.all(
        current.current.flows
          .filter((flow) => !finished.has(flow.id))
          .map(async (flow) => {
            try {
              const data = await api<Json>(
                `/workflows/${encodeURIComponent(flow.id)}/numerical-progress`,
                "GET",
                undefined,
                abort.signal,
              );
              if (abort.signal.aborted) return;
              setNumerics((old) => ({
                ...old,
                [flow.id]: { ...data, stale: false },
              }));
              if (
                [
                  "completed",
                  "completed_with_failures",
                  "failed",
                  "cancelled",
                ].includes(flow.status)
              )
                finished.add(flow.id);
            } catch (error) {
              if (!abort.signal.aborted)
                setNumerics((old) => ({
                  ...old,
                  [flow.id]: {
                    ...old[flow.id],
                    stale: true,
                    error: String(error),
                  },
                }));
            }
          }),
      );
      polling = false;
      if (
        !abort.signal.aborted &&
        current.current.flows.some((flow) => !finished.has(flow.id))
      )
        timer = setTimeout(poll, 1000);
    };
    const resume = () => {
      clearTimeout(timer);
      void poll();
    };
    void poll();
    document.addEventListener("visibilitychange", resume);
    return () => {
      abort.abort();
      clearTimeout(timer);
      document.removeEventListener("visibilitychange", resume);
    };
  }, [sid, numericalKey]);
  const upsertDraft = useCallback((draft: Json) => {
    if (draft.session_id !== identity.current) return;
    sequence.current++;
    setState((old) => {
      const next = {
        ...old,
        drafts: old.drafts.some((item) => item.id === draft.id)
          ? old.drafts.map((item) => (item.id === draft.id ? draft : item))
          : [...old.drafts, draft],
      };
      current.current = next;
      return next;
    });
  }, []);
  const upsertFlow = useCallback((flow: Json) => {
    if (flow.session_id !== identity.current) return;
    sequence.current++;
    setState((old) => {
      const next = {
        ...old,
        flows: old.flows.some((item) => item.id === flow.id)
          ? old.flows.map((item) => (item.id === flow.id ? flow : item))
          : [...old.flows, flow],
        loading: false,
        updated: Date.now(),
      };
      current.current = next;
      return next;
    });
  }, []);
  const updateAsset = useCallback((asset: Json) => {
    if (identity.current !== sid || asset.project_id !== projectId) return;
    setAssets(old => old.map(item => item.id === asset.id && item.revision <= asset.revision ? asset : item));
  }, [sid, projectId]);
  return {
    ...state,
    catalog,
    numerics,
    environment,
    assets,
    updateAsset,
    catalogError,
    refresh,
    refreshCapabilities,
    upsertDraft,
    upsertFlow,
  };
}
export type WorkflowController = ReturnType<typeof useScientificWorkflows>;
