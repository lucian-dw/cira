import { useCallback, useEffect, useRef, useState } from "react";
import {
  BookOpen,
  ChartNoAxesCombined,
  Check,
  LoaderCircle,
  Monitor,
  ScanSearch,
  Server,
} from "lucide-react";
import { api, type Json } from "../lib/api";
import { ConnectionsPanel } from "./Sheets";
import SetupShell from "./setup/SetupShell";
import EnvironmentStep from "./setup/EnvironmentStep";
import LibraryStep from "./setup/LibraryStep";
import SshConnectionPanel from "./setup/SshConnectionPanel";
import "../styles/onboarding.css";
import { nativeConnection } from "../lib/nativeConnection";
import { useWorkspaceLocation } from "../lib/useWorkspaceLocation";

export const personas = [
  {
    id: "guided",
    name: "科学计算探索者",
    short: "探索者",
    description: "从物理模型与标准算例开始，理解每一步重建。",
    outcome: "逐步引导 · 解释原理",
    icon: BookOpen,
  },
  {
    id: "researcher",
    name: "反问题研究者",
    short: "研究者",
    description: "复现论文、调试算子与伴随检验，迭代反演方法。",
    outcome: "完整参数 · 实验迭代",
    icon: ScanSearch,
  },
  {
    id: "evaluator",
    name: "应用评估者",
    short: "评估者",
    description: "在统一数据与指标下，对比成像质量与计算表现。",
    outcome: "公平对比 · 结果解读",
    icon: ChartNoAxesCombined,
  },
];

export function LibrarySetup(props: {
  environment: Json;
  onChange: () => void;
}) {
  return <LibraryStep {...props} />;
}

const pageCopy = [
  {
    title: "选择你的研究画像",
    description: "选择协作方式，继续配置环境；之后可随时切换。",
  },
  {
    title: "工作空间连接",
    description: "在当前宿主运行，或连接实验室的 SSH 服务器。",
  },
  {
    title: "你的成像算法库",
    description: "从经典重建到全波形反演，为研究选择合适的方法。",
  },
  {
    title: "连接你的模型",
    description: "选择模型服务商，连接用于规划实验与分析结果的 API。",
  },
];

export default function ScienceSetup({
  initialStep,
  onClose,
  onDone,
}: {
  initialStep?: number;
  onClose: () => void;
  onDone: () => void;
}) {
  const workspace = useWorkspaceLocation();
  const remoteWorkspace =
    workspace?.mode === "remote" || workspace?.mode === "server";
  const [step, setStep] = useState(Math.max(0, Math.min(3, initialStep ?? 0)));
  const [direction, setDirection] = useState<"right" | "left">("right");
  const [persona, setPersona] = useState("researcher");
  const [environment, setEnvironment] = useState<Json>({});
  const [location, setLocation] = useState<"local" | "remote">("local");
  const [execution, setExecution] = useState("local-trusted");
  const [confirmed, setConfirmed] = useState(false);
  const [sshConnected, setSshConnected] = useState(false);
  const [remoteReady, setRemoteReady] = useState(false);
  const [computeHost, setComputeHost] = useState("");
  const [remoteBusy, setRemoteBusy] = useState(false);
  const [probing, setProbing] = useState(false);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<{ step: number; text: string } | null>(
    null,
  );
  const [completed, setCompleted] = useState<number[]>([]);
  const personaTimer = useRef<ReturnType<typeof setTimeout> | undefined>(
    undefined,
  );
  const lock = useRef(false);
  const probeLock = useRef(false);
  const autoProbed = useRef(false);
  const mounted = useRef(true);
  const activeStep = useRef(step);
  activeStep.current = step;

  useEffect(() => {
    let disposed = false;
    const refresh = async () => {
      const snapshot = await nativeConnection()?.snapshot();
      if (disposed || !snapshot?.status.connected) return;
      setLocation("remote");
      setSshConnected(true);
      setRemoteReady(
        snapshot.status.mode === "compute" ||
          snapshot.workspace.mode === "remote",
      );
      setComputeHost(
        snapshot.status.mode === "compute"
          ? snapshot.status.executor || snapshot.status.hostname || "服务器"
          : "",
      );
    };
    const ready = () => {
      void refresh().catch((error) => {
        if (!disposed) setError({ step: 1, text: String(error) });
      });
    };
    ready();
    window.addEventListener("cira-native-ready", ready);
    return () => {
      disposed = true;
      window.removeEventListener("cira-native-ready", ready);
    };
  }, []);

  useEffect(() => {
    mounted.current = true;
    const controller = new AbortController();
    void Promise.all([
      api("/preferences/persona", "GET", undefined, controller.signal),
      api("/onboarding", "GET", undefined, controller.signal),
      api("/environments", "GET", undefined, controller.signal),
    ])
      .then(([p, o, e]) => {
        if (!mounted.current || controller.signal.aborted) return;
        setPersona(p.persona_id ?? "researcher");
        setEnvironment(e.current ?? {});
        setExecution(
          e.current?.capabilities?.bwrap ? "linux-bwrap" : "local-trusted",
        );
        if (initialStep === undefined)
          setStep(Math.max(0, Math.min(3, o.step ?? 0)));
      })
      .catch((e) => {
        if (mounted.current && !controller.signal.aborted)
          setError({ step: activeStep.current, text: String(e) });
      })
      .finally(() => {
        if (mounted.current && !controller.signal.aborted) setLoading(false);
      });
    return () => {
      mounted.current = false;
      controller.abort();
      clearTimeout(personaTimer.current);
    };
  }, []);

  const probe = useCallback(async () => {
    if (probeLock.current) return;
    probeLock.current = true;
    setProbing(true);
    setError(null);
    try {
      const next = await api("/environments/local/probe", "POST", {});
      if (mounted.current) {
        setEnvironment(next);
        setExecution(
          next.capabilities?.bwrap ? "linux-bwrap" : "local-trusted",
        );
        setConfirmed(false);
      }
    } catch (e) {
      if (mounted.current) setError({ step: 1, text: String(e) });
    } finally {
      probeLock.current = false;
      if (mounted.current) setProbing(false);
    }
  }, []);

  useEffect(() => {
    if (
      step === 1 &&
      !loading &&
      location === "local" &&
      !environment.capabilities?.cpu_count &&
      !autoProbed.current
    ) {
      autoProbed.current = true;
      void probe();
    }
  }, [step, loading, location, environment.capabilities?.cpu_count, probe]);

  const act = async (action: () => Promise<void>) => {
    if (lock.current || remoteBusy) return;
    lock.current = true;
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (e) {
      if (mounted.current)
        setError({ step: activeStep.current, text: String(e) });
    } finally {
      lock.current = false;
      if (mounted.current) setBusy(false);
    }
  };

  const persistPersona = (id = persona) =>
    api("/preferences/persona", "PUT", { persona_id: id });

  const showStep = (next: number) => {
    clearTimeout(personaTimer.current);
    setDirection(next >= activeStep.current ? "right" : "left");
    setStep(next);
  };

  const move = (next: number) => {
    clearTimeout(personaTimer.current);
    if (next === step) return;
    return act(async () => {
      if (step === 0) await persistPersona();
      await api("/onboarding", "PUT", { step: next, status: "in_progress" });
      if (mounted.current) {
        showStep(next);
        setError(null);
      }
    });
  };

  const choosePersona = (id: string) => {
    clearTimeout(personaTimer.current);
    setPersona(id);
    setError(null);
    personaTimer.current = setTimeout(
      () => {
        void act(async () => {
          await persistPersona(id);
          await api("/onboarding", "PUT", { step: 1, status: "in_progress" });
          if (mounted.current) {
            setCompleted((old) => [...new Set([...old, 0])]);
            showStep(1);
          }
        });
      },
      matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : 340,
    );
  };

  const finish = () => {
    clearTimeout(personaTimer.current);
    return act(async () => {
      await persistPersona();
      await api("/onboarding", "PUT", {
        step,
        status: "ready_with_pending_capabilities",
      });
      onDone();
      onClose();
    });
  };

  const next = () => {
    clearTimeout(personaTimer.current);
    return act(async () => {
      if (step === 0) await persistPersona();
      if (step === 1) {
        if (location === "remote") {
          if (!remoteReady) throw new Error("请先连接服务器，或选择稍后配置。");
        } else {
          if (!confirmed) throw new Error("请先确认当前环境的执行权限。");
          await api("/environments/local/execution", "POST", {
            execution,
            confirmed: true,
          });
        }
      }
      if (step === 3) {
        await api("/onboarding", "PUT", {
          step: 3,
          status: "ready_with_pending_capabilities",
        });
        onDone();
        onClose();
        return;
      }
      await api("/onboarding", "PUT", {
        step: step + 1,
        status: "in_progress",
      });
      if (mounted.current) {
        setCompleted((old) => [...new Set([...old, step])]);
        showStep(step + 1);
        setError(null);
      }
    });
  };

  const close = () => {
    clearTimeout(personaTimer.current);
    onClose();
  };

  return (
    <SetupShell
      step={step}
      direction={direction}
      completed={completed}
      busy={busy || remoteBusy}
      loading={loading}
      onClose={close}
      onStep={(value) => void move(value)}
      onNext={() => void next()}
      onSkip={() => void finish()}
      nextLabel={
        step === 0
          ? "继续"
          : step === 1
            ? location === "remote" && !remoteReady
              ? sshConnected
                ? "工作台待就绪"
                : "请先连接服务器"
              : !confirmed && location === "local"
                ? "请先确认权限"
                : "使用此环境"
            : step === 2
              ? "继续"
              : "进入工作台"
      }
      nextDisabled={
        step === 1 &&
        (probing || (location === "local" ? !confirmed : !remoteReady))
      }
    >
      <h2 tabIndex={-1} className="onboarding-title">
        {pageCopy[step].title}
      </h2>
      <p className="setup-description">{pageCopy[step].description}</p>
      {loading ? (
        <div className="setup-loading">
          <LoaderCircle className="spinner" size={20} />
          <span>正在读取已保存的设置…</span>
        </div>
      ) : (
        <>
          {(step === 1 || step === 2) && (
            <div className="setup-workspace-status" role="status">
              {remoteWorkspace ? <Server size={18} /> : <Monitor size={18} />}
              <div>
                <strong>
                  当前工作台 ·{" "}
                  {remoteWorkspace
                    ? workspace.host
                    : workspace
                      ? "本机"
                      : environment.display_name || "当前宿主"}
                </strong>
                <span>
                  {step === 2 ? "算法安装位置" : "会话与实验所在位置"} ·{" "}
                  {environment.display_name || workspace?.host || "当前宿主"}
                </span>
              </div>
              <span className="setup-active-badge">
                <Check size={14} />
                正在使用
              </span>
            </div>
          )}
          {step === 0 && (
            <>
              <div
                className="onboarding-personas"
                role="radiogroup"
                aria-label="研究协作方式"
              >
                {personas.map((item) => {
                  const selected = persona === item.id;
                  return (
                    <label
                      key={item.id}
                      className={`onboarding-persona ${selected ? "is-selected" : ""}`}
                    >
                      <input
                        type="radio"
                        name="research-persona"
                        value={item.id}
                        aria-describedby={`persona-${item.id}-description`}
                        checked={selected}
                        disabled={busy}
                        onClick={() => {
                          if (selected) choosePersona(item.id);
                        }}
                        onChange={() => choosePersona(item.id)}
                      />
                      <div className="onboarding-persona-top">
                        <span className="onboarding-persona-icon">
                          <item.icon
                            size={21}
                            strokeWidth={1.8}
                            aria-hidden="true"
                          />
                        </span>
                        <span
                          className="onboarding-persona-check"
                          aria-hidden="true"
                        >
                          {selected && <Check size={12} />}
                        </span>
                      </div>
                      <strong>{item.name}</strong>
                      <p id={`persona-${item.id}-description`}>
                        {item.description}
                      </p>
                      <span className="onboarding-persona-outcome">
                        {item.outcome}
                      </span>
                    </label>
                  );
                })}
              </div>
            </>
          )}
          {step === 1 && (
            <EnvironmentStep
              environment={environment}
              remoteWorkspace={remoteWorkspace}
              location={location}
              disabled={busy || remoteBusy}
              onLocation={(value) => {
                if (busy || remoteBusy) return;
                setLocation(value);
                setError(null);
              }}
              probing={probing}
              onProbe={() => void probe()}
              execution={execution}
              onExecution={(value) => {
                setExecution(value);
                setConfirmed(false);
              }}
              confirmed={confirmed}
              onConfirm={setConfirmed}
              ssh={
                <SshConnectionPanel
                  onBusyChange={setRemoteBusy}
                  onConnectionChange={(connected, ready) => {
                    setSshConnected(connected);
                    setRemoteReady(ready);
                    if (!connected) setComputeHost("");
                  }}
                  onConnected={(snapshot) => {
                    setRemoteReady(
                      snapshot.status.mode === "compute" ||
                        snapshot.workspace.mode === "remote",
                    );
                    setComputeHost(
                      snapshot.status.mode === "compute"
                        ? snapshot.status.executor ||
                            snapshot.status.hostname ||
                            "服务器"
                        : "",
                    );
                    void api("/environments")
                      .then((result) => {
                        if (mounted.current)
                          setEnvironment(result.current ?? {});
                      })
                      .catch((error) => {
                        if (mounted.current)
                          setError({ step: 1, text: String(error) });
                      });
                    onDone();
                  }}
                />
              }
            />
          )}
          {step === 2 && (
            <>
              {computeHost && !remoteWorkspace && (
                <div className="setup-compute-target">
                  <Server size={15} />
                  <span>SSH 算力 · {computeHost} 已连接</span>
                  <button
                    type="button"
                    className="text-link"
                    onClick={() => {
                      setLocation("remote");
                      void move(1);
                    }}
                  >
                    配置远程工作台
                  </button>
                </div>
              )}
              <LibrarySetup environment={environment} onChange={onDone} />
            </>
          )}
          {step === 3 && (
            <>
              <div className="setup-credential-host">
                <span>密钥保存与请求位置</span>
                <strong>
                  {environment.credential_host ||
                    environment.model_request_host ||
                    "当前宿主"}
                </strong>
              </div>
              <ConnectionsPanel onDone={onDone} />
              <p className="setup-model-note">
                也可以稍后连接模型，先浏览项目与成像算法目录。
              </p>
            </>
          )}
        </>
      )}
      {error?.step === step && (
        <div className="setup-error" role="alert">
          <strong>设置暂未保存</strong>
          <p>{error.text}</p>
          <span>请核对后重试；已提交的 SSH 密码需重新填写。</span>
        </div>
      )}
    </SetupShell>
  );
}
