import { displayName } from "../../lib/brand";
import { useEffect, useRef, useState } from "react";
import {
  ArrowUpRight,
  CheckCircle2,
  Check,
  ArrowLeft,
  RefreshCw,
  LoaderCircle,
  LockKeyhole,
  Plus,
  Server,
  ShieldCheck,
} from "lucide-react";
import {
  nativeConnection,
  type ConnectionSnapshot,
  type SshConfig,
} from "../../lib/nativeConnection";
import Select from "../../components/ui/Select";
import { useWorkspaceLocation } from "../../lib/useWorkspaceLocation";
import "./ssh.css";

const setupSteps = ["连接", "环境", "传输", "安装", "启动"];

type Props = {
  onConnected?: (snapshot: ConnectionSnapshot) => void;
  onBusyChange?: (busy: boolean) => void;
  onConnectionChange?: (connected: boolean, ready: boolean) => void;
};
const empty: SshConfig = {
  name: "",
  host: "",
  username: "",
  port: 22,
  mode: "managed",
};

export default function SshConnectionPanel({
  onConnected,
  onBusyChange,
  onConnectionChange,
}: Props) {
  const workspace = useWorkspaceLocation();
  const [supported, setSupported] = useState(!!nativeConnection());
  const [config, setConfig] = useState<SshConfig>(empty);
  const [port, setPort] = useState("22");
  const [selectedProfile, setSelectedProfile] = useState("");
  const [snapshot, setSnapshot] = useState<ConnectionSnapshot>();
  const [pending, setPending] = useState<"probe" | "connect" | "check" | null>(
    null,
  );
  const [error, setError] = useState("");
  const [pin, setPin] = useState<{ fingerprint: string; known: boolean }>();
  const [trusted, setTrusted] = useState(false);
  // Installing an application key changes persistent access. Never preselect consent.
  const [enroll, setEnroll] = useState(false);
  const [connected, setConnected] = useState(false);
  const [step, setStep] = useState<"details" | "confirm" | "connected">(
    "details",
  );
  const stepHeading = useRef<HTMLHeadingElement>(null);
  const initialized = useRef(false);
  const password = useRef<HTMLInputElement>(null);
  const form = useRef<HTMLFormElement>(null);
  const epoch = useRef(0);
  const request = useRef<number | undefined>(undefined);
  const alive = useRef(true);
  const cancelPending = useRef(false);
  const submission = useRef(false);
  const callbacks = useRef({ onConnected, onBusyChange, onConnectionChange });
  callbacks.current = { onConnected, onBusyChange, onConnectionChange };
  const busy = !!pending || !!snapshot?.operation.busy;

  useEffect(() => {
    if (step === "confirm") {
      stepHeading.current?.focus({ preventScroll: true });
      stepHeading.current?.closest(".ssh-confirm-step")?.scrollIntoView({
        block: "nearest",
        behavior: "smooth",
      });
    }
  }, [step]);
  useEffect(() => {
    callbacks.current.onBusyChange?.(busy);
  }, [busy]);
  const ready =
    connected &&
    (snapshot?.status.mode === "compute" ||
      snapshot?.workspace.mode === "remote");
  useEffect(() => {
    callbacks.current.onConnectionChange?.(connected, ready);
  }, [connected, ready]);
  useEffect(() => {
    alive.current = true;
    const ready = () => setSupported(!!nativeConnection());
    window.addEventListener("cira-native-ready", ready);
    let timer: ReturnType<typeof setTimeout>;
    let disposed = false;
    const poll = async () => {
      const bridge = nativeConnection();
      const generation = epoch.current;
      if (!bridge) return;
      ready();
      try {
        const value = await bridge.snapshot();
        if (disposed || generation !== epoch.current) return;
        setSnapshot(value);
        setConnected(!!value.status.connected);
        if (!initialized.current) {
          initialized.current = true;
          if (value.status.connected) {
            setStep("connected");
            callbacks.current.onConnected?.(value);
          }
        }
        const operation = value.operation;
        if (!value.status.connected && !operation.busy) {
          setStep((current) => (current === "connected" ? "details" : current));
        }
        if (
          request.current === operation.id &&
          operation.kind === "connect" &&
          value.status.connected
        ) {
          setStep("connected");
        }
        if (request.current === operation.id && !operation.busy) {
          request.current = undefined;
          submission.current = false;
          setPending(null);
          if (operation.error) setError(operation.error);
          else if (
            operation.kind === "probe" &&
            operation.result?.ok &&
            operation.result.fingerprint
          ) {
            setPin({
              fingerprint: operation.result.fingerprint,
              known: !!operation.result.known,
            });
            setTrusted(false);
            setStep("confirm");
          } else if (operation.result?.ok === false) {
            setError(
              operation.result.message ||
                "检查未完成，请核对服务器信息后重试。",
            );
          } else if (
            ["connect", "check"].includes(operation.kind || "") &&
            operation.result?.ok &&
            value.status.connected
          ) {
            setConnected(true);
            setStep("connected");
            callbacks.current.onConnected?.(value);
          } else if (operation.kind === "connect") {
            setError("尚未确认服务器连接成功，请检查连接状态后重试。");
          }
        }
      } catch {
        if (!disposed && generation === epoch.current) {
          setError(
            `本地连接通道已失效，请在 ${displayName} 桌面本地工作空间重新打开设置。`,
          );
          submission.current = false;
          setPending(null);
          setConnected(false);
        }
      }
    };
    const tick = async () => {
      await poll();
      if (!disposed) timer = setTimeout(tick, 700);
    };
    void tick();
    return () => {
      disposed = true;
      alive.current = false;
      epoch.current++;
      clearTimeout(timer);
      window.removeEventListener("cira-native-ready", ready);
      if (request.current !== undefined)
        void nativeConnection()
          ?.cancel(request.current)
          .catch(() => {});
      if (password.current) password.current.value = "";
      callbacks.current.onBusyChange?.(false);
    };
  }, []);

  const invalidate = () => {
    epoch.current++;
    setStep("details");
    setSelectedProfile("");
    setPin(undefined);
    setTrusted(false);
    setEnroll(false);
    setError("");
  };
  const change = (key: keyof SshConfig, value: string) => {
    invalidate();
    setConfig((current) => ({ ...current, [key]: value }));
  };
  const submit = async (kind: "probe" | "connect" | "check") => {
    const bridge = nativeConnection();
    if (!bridge || busy || submission.current) return;
    if (kind !== "check" && !form.current?.reportValidity()) return;
    if (
      kind !== "check" &&
      (!config.host.trim() ||
        !config.username.trim() ||
        !/^\d+$/.test(port) ||
        +port < 1 ||
        +port > 65535)
    ) {
      setError("请填写服务器地址、用户名，以及 1–65535 之间的 SSH 端口。");
      return;
    }
    if (kind === "connect" && (!pin || !trusted || !enroll)) {
      setError(`请先核对服务器指纹，并明确授权使用或安装 ${displayName} 专用密钥。`);
      return;
    }
    submission.current = true;
    const generation = ++epoch.current;
    const value = {
      ...config,
      name: config.name.trim(),
      host: config.host.trim(),
      username: config.username.trim(),
      port: +port,
    };
    cancelPending.current = false;
    setPending(kind);
    setError("");
    if (kind === "probe") {
      setPin(undefined);
      setTrusted(false);
    }
    // The secret stays out of React state and is cleared before the async request.
    let secret = kind === "connect" ? password.current?.value || "" : "";
    if (kind === "connect" && password.current) password.current.value = "";
    try {
      const receipt =
        kind === "check"
          ? await bridge.check()
          : kind === "probe"
            ? await bridge.probe(value)
            : await bridge.connect(
                { ...value, enroll_key: enroll },
                secret,
                pin?.fingerprint,
              );
      secret = "";
      if (!alive.current || generation !== epoch.current) {
        if (receipt.operation_id !== undefined)
          void bridge.cancel(receipt.operation_id);
        return;
      }
      if (!receipt.ok || receipt.operation_id === undefined) {
        submission.current = false;
        setPending(null);
        setError(receipt.message || "连接请求未被接受，请核对后重试。");
      } else {
        request.current = receipt.operation_id;
        if (cancelPending.current) await bridge.cancel(receipt.operation_id);
      }
    } catch {
      if (alive.current && generation === epoch.current) {
        submission.current = false;
        setPending(null);
        setError("无法提交连接请求，请检查本地桌面连接后重试。");
      }
    } finally {
      secret = "";
    }
  };
  const cancel = async () => {
    cancelPending.current = true;
    if (password.current) password.current.value = "";
    const id =
      request.current ??
      (snapshot?.operation.busy ? snapshot.operation.id : undefined);
    if (id === undefined) return;
    try {
      const receipt = await nativeConnection()?.cancel(id);
      if (receipt && !receipt.ok) setError(receipt.message || "操作已结束。");
    } catch {
      setError("取消请求未送达，请重试。");
    }
  };

  const checks = snapshot?.status.checks ?? [];
  const setupStep =
    snapshot?.status.mode !== "compute" &&
    ["connect", "check"].includes(snapshot?.operation.kind || "")
      ? snapshot?.status.setup_step
      : undefined;
  const elapsed = snapshot?.status.setup_started_at
    ? Math.max(
        0,
        Math.floor(Date.now() / 1000 - snapshot.status.setup_started_at),
      )
    : 0;
  const activeProfile = snapshot?.profiles.find(
    (profile) =>
      (profile.id || profile.profile_id) === snapshot.status.profile_id,
  );
  const selectProfile = (
    profile: SshConfig,
    mode = profile.mode || "managed",
  ) => {
    invalidate();
    setConfig({
      name: profile.name,
      host: profile.host,
      username: profile.username,
      port: profile.port,
      mode,
    });
    setPort(String(profile.port));
  };
  if (!supported)
    return (
      <div className="onboarding-bridge-note" role="status">
        <LockKeyhole size={16} />
        <p>
          {workspace && workspace.mode !== "local"
            ? "管理连接：应用菜单 → 本地 / 服务器连接…"
            : `请在 ${displayName} 桌面应用中配置 SSH 连接。`}
        </p>
      </div>
    );
  return (
    <section className="onboarding-ssh" aria-label="SSH 服务器连接">
      {connected && (
        <div
          className="ssh-connection-summary"
          role="status"
          aria-live="polite"
        >
          <CheckCircle2 size={18} />
          <div>
            <strong>SSH 已连接 · {snapshot?.status.hostname}</strong>
            <p>
              {snapshot?.status.mode === "compute"
                ? "本地工作台 · 远端算力"
                : snapshot?.workspace.mode === "remote"
                  ? "远程工作台 · 正在使用"
                  : "远程工作台 · 待就绪"}
            </p>
          </div>
          {!busy && activeProfile && snapshot?.status.mode === "compute" && (
            <button
              type="button"
              className="secondary"
              onClick={() => selectProfile(activeProfile, "managed")}
            >
              启用远程工作台
            </button>
          )}
        </div>
      )}
      {busy && (
        <div
          className="ssh-setup-progress"
          role="status"
          aria-live="polite"
        >
          <div className="ssh-progress-heading">
            <LoaderCircle size={15} className="spinner" />
            <strong>
              {snapshot?.operation.cancel_requested
                ? "正在中止连接步骤…"
                : snapshot?.status.message || "正在连接…"}
            </strong>
            {setupStep && (
              <span className="ssh-progress-time">
                已用时{" "}
                {elapsed < 60
                  ? `${elapsed} 秒`
                  : `${Math.floor(elapsed / 60)} 分 ${elapsed % 60} 秒`}
              </span>
            )}
            <button
              type="button"
              className="secondary"
              disabled={!!snapshot?.operation.cancel_requested}
              onClick={() => void cancel()}
            >
              取消
            </button>
          </div>
          {setupStep && (
            <ol
              className="ssh-setup-steps"
              aria-label={`工作台准备进度：第 ${setupStep} 步，共 5 步`}
            >
              {setupSteps.map((label, index) => (
                <li
                  key={label}
                  className={
                    index + 1 < setupStep
                      ? "is-done"
                      : index + 1 === setupStep
                        ? "is-current"
                        : ""
                  }
                  aria-current={index + 1 === setupStep ? "step" : undefined}
                >
                  {index + 1 < setupStep ? (
                    <Check size={13} />
                  ) : (
                    <span>{index + 1}</span>
                  )}
                  {label}
                </li>
              ))}
            </ol>
          )}
        </div>
      )}
      <div className={`onboarding-ssh-layout is-${step}`}>
        {step !== "connected" && (
          <form
            ref={form}
            className="onboarding-ssh-form"
            onSubmit={(event) => {
              event.preventDefault();
              void submit(step === "confirm" ? "connect" : "probe");
            }}
          >
            {step === "details" ? (
              <>
                <fieldset disabled={busy || !supported} className="ssh-fields">
                  <div className="onboarding-ssh-fields">
                    <label className="setup-field ssh-host">
                      <span>服务器地址</span>
                      <input
                        name="ssh-host"
                        required
                        autoComplete="off"
                        autoCapitalize="none"
                        spellCheck={false}
                        value={config.host}
                        onChange={(e) => change("host", e.target.value)}
                        placeholder="IP 地址或 SSH 别名…"
                      />
                    </label>
                    <label className="setup-field ssh-port">
                      <span>SSH 端口</span>
                      <input
                        name="ssh-port"
                        type="number"
                        min="1"
                        max="65535"
                        required
                        inputMode="numeric"
                        value={port}
                        onChange={(e) => {
                          invalidate();
                          setPort(e.target.value);
                        }}
                      />
                    </label>
                    <label className="setup-field ssh-user">
                      <span>用户名</span>
                      <input
                        name="ssh-user"
                        required
                        autoComplete="off"
                        autoCapitalize="none"
                        spellCheck={false}
                        value={config.username}
                        onChange={(e) => change("username", e.target.value)}
                        placeholder="服务器登录用户名…"
                      />
                    </label>
                    <label className="setup-field ssh-name">
                      <span>
                        连接名称 <small>选填</small>
                      </span>
                      <input
                        name="ssh-name"
                        value={config.name}
                        onChange={(e) => change("name", e.target.value)}
                        placeholder="如：实验室 A100…"
                      />
                    </label>
                    <div className="setup-field ssh-password">
                      <span>服务器用途</span>
                      <Select
                        aria-label="服务器用途"
                        value={config.mode || "managed"}
                        disabled={busy || !supported}
                        onValueChange={(value) => change("mode", value)}
                        options={[
                          {
                            value: "managed",
                            label: "完整远程工作台 · 推荐",
                            description:
                              "Harness、算法与实验在服务器，桌面通过 SSH 连接",
                          },
                          {
                            value: "compute",
                            label: "本地工作台 + 远端算力",
                            description:
                              "会话与 API 留在本机，通过 SSH 操作远端项目",
                          },
                        ]}
                      />
                    </div>
                  </div>
                </fieldset>
                <div className="ssh-actions onboarding-ssh-actions">
                  <button
                    type="submit"
                    className="primary"
                    disabled={busy || !supported}
                  >
                    {pending === "probe" ? (
                      <LoaderCircle size={14} className="spinner" />
                    ) : (
                      <ShieldCheck size={14} />
                    )}
                    下一步 · 核验服务器
                  </button>
                </div>
              </>
            ) : (
              <div className="ssh-confirm-step">
                <header className="ssh-confirm-heading">
                  <button
                    type="button"
                    className="icon-button"
                    aria-label="返回服务器信息"
                    disabled={busy}
                    onClick={() => setStep("details")}
                  >
                    <ArrowLeft size={16} />
                  </button>
                  <div>
                    <h3 ref={stepHeading} tabIndex={-1}>
                      确认服务器连接
                    </h3>
                    <p>
                      {config.username}@{config.host}:{port}
                    </p>
                  </div>
                </header>
                <fieldset
                  disabled={busy}
                  className="ssh-fields onboarding-ssh-trust"
                >
                  <div className="onboarding-fingerprint">
                    <ShieldCheck size={18} />
                    <div>
                      <strong>
                        {pin?.known
                          ? "指纹与已保存记录一致"
                          : "请核对服务器主机指纹"}
                      </strong>
                      <code>{pin?.fingerprint}</code>
                    </div>
                  </div>
                  <label className="setup-field ssh-password">
                    <span>
                      登录密码 <small>专用密钥已配置可留空</small>
                    </span>
                    <input
                      ref={password}
                      name="ssh-password"
                      type="password"
                      autoComplete="new-password"
                      placeholder="首次配置密钥时使用…"
                    />
                  </label>
                  <label className="ssh-check">
                    <input
                      type="checkbox"
                      checked={trusted}
                      onChange={(e) => setTrusted(e.target.checked)}
                    />
                    <span>已核对指纹，信任此服务器。</span>
                  </label>
                  <label className="ssh-check">
                    <input
                      type="checkbox"
                      checked={enroll}
                      onChange={(e) => setEnroll(e.target.checked)}
                    />
                    <span>
                      允许使用 {displayName} 专用密钥，首次连接时将公钥写入服务器。
                    </span>
                  </label>
                  {config.mode === "managed" && (
                    <p className="onboarding-field-note">
                      连接后将安装并启动远程 Harness。
                    </p>
                  )}
                </fieldset>
                <div className="ssh-actions onboarding-ssh-actions">
                  <button
                    type="submit"
                    className="primary"
                    disabled={busy || !trusted || !enroll}
                  >
                    {pending === "connect" ? (
                      <LoaderCircle size={14} className="spinner" />
                    ) : (
                      <ArrowUpRight size={14} />
                    )}
                    确认并连接
                  </button>
                </div>
              </div>
            )}
          </form>
        )}
        {step !== "confirm" && (
          <aside
            className="onboarding-saved-servers"
            aria-label="已保存的服务器"
          >
            <header>
              <h3>已保存的服务器</h3>
              <Server size={15} />
            </header>
            {snapshot?.profiles.length ? (
              <div className="onboarding-profile-list">
                {snapshot.profiles.map((profile, index) => {
                  const active =
                    !!snapshot.status.connected &&
                    (profile.id || profile.profile_id) ===
                      snapshot.status.profile_id;
                  return (
                    <button
                      type="button"
                      key={profile.id || index}
                      className={
                        active
                          ? "is-active"
                          : selectedProfile === String(index)
                            ? "is-selected"
                            : ""
                      }
                      disabled={busy}
                      onClick={() => {
                        selectProfile(profile);
                        setSelectedProfile(String(index));
                      }}
                    >
                      <span>
                        <strong>{profile.name || profile.host}</strong>
                        <small>
                          {profile.username}@{profile.host}:{profile.port}
                        </small>
                      </span>
                      {active ? (
                        <span className="ssh-active-profile">
                          <CheckCircle2 size={14} />
                          {snapshot.workspace.mode === "remote"
                            ? "当前工作台"
                            : "已连接"}
                        </span>
                      ) : (
                        <ArrowUpRight size={14} />
                      )}
                    </button>
                  );
                })}
                <button
                  type="button"
                  className="onboarding-new-profile"
                  disabled={busy}
                  onClick={() => {
                    invalidate();
                    setConfig(empty);
                    setPort("22");
                  }}
                >
                  <Plus size={13} />
                  新建连接
                </button>
              </div>
            ) : (
              <p className="onboarding-profile-empty">连接成功后保存在这里。</p>
            )}
          </aside>
        )}
      </div>
      {connected && checks.length > 0 && (
        <div className="ssh-environment-checks" aria-label="远端环境检查">
          {checks.map((check) => (
            <div
              className={`ssh-environment-check ${check.status}`}
              key={check.id}
            >
              {check.status === "checking" ? (
                <LoaderCircle size={15} className="spinner" />
              ) : check.status === "ready" ? (
                <CheckCircle2 size={15} />
              ) : (
                <Server size={15} />
              )}
              <div>
                <strong>{check.label}</strong>
                <pre>{check.detail || "正在检查…"}</pre>
              </div>
              {check.status === "error" && (
                <button
                  type="button"
                  className="secondary"
                  disabled={busy}
                  onClick={() => void submit("check")}
                >
                  <RefreshCw size={13} />
                  重试
                </button>
              )}
            </div>
          ))}
        </div>
      )}
      {error && (
        <p className="setup-error" role="alert">
          {error}
        </p>
      )}
    </section>
  );
}
