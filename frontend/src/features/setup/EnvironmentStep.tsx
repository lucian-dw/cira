import {
  Cpu,
  HardDrive,
  LoaderCircle,
  Monitor,
  RefreshCw,
  Server,
  ShieldCheck,
  Zap,
} from "lucide-react";
import type { ReactNode } from "react";
import type { Json } from "../../lib/api";
import Select from "../../components/ui/Select";

export default function EnvironmentStep({
  environment,
  remoteWorkspace = false,
  location,
  onLocation,
  probing,
  onProbe,
  execution,
  onExecution,
  confirmed,
  onConfirm,
  ssh,
  disabled = false,
}: {
  environment: Json;
  remoteWorkspace?: boolean;
  disabled?: boolean;
  location: "local" | "remote";
  onLocation: (value: "local" | "remote") => void;
  probing: boolean;
  onProbe: () => void;
  execution: string;
  onExecution: (value: string) => void;
  confirmed: boolean;
  onConfirm: (value: boolean) => void;
  ssh: ReactNode;
}) {
  const capabilities = environment.capabilities ?? {};
  const detected = !!capabilities.cpu_count;
  return (
    <div className="environment-step-compact">
      <div className="environment-top-bar">
        <div
          className="setup-segmented environment-switch"
          role="group"
          aria-label="运行位置"
        >
          <button
            type="button"
            disabled={disabled || probing}
            aria-pressed={location === "local"}
            onClick={() => onLocation("local")}
          >
            {remoteWorkspace ? <Server size={16} /> : <Monitor size={16} />}
            <span>{remoteWorkspace ? "当前服务器" : "本地电脑"}</span>
          </button>
          <button
            type="button"
            disabled={disabled || probing}
            aria-pressed={location === "remote"}
            onClick={() => onLocation("remote")}
          >
            <Server size={16} />
            <span>{remoteWorkspace ? "连接其他服务器" : "服务器 SSH"}</span>
          </button>
        </div>
        {location === "local" && (
          <button
            type="button"
            className="secondary compact-probe-btn"
            onClick={onProbe}
            disabled={probing || disabled}
          >
            {probing ? (
              <LoaderCircle size={13} className="spinner" />
            ) : (
              <RefreshCw size={13} />
            )}
            <span>
              {probing ? "正在探测…" : detected ? "重新探测硬件" : "探测硬件"}
            </span>
          </button>
        )}
      </div>

      {location === "remote" ? (
        ssh
      ) : (
        <div className="environment-local-compact onboarding-disclosure">
          <div className="environment-card compact-env-card">
            <header className="compact-env-header">
              <span className="environment-symbol">
                {remoteWorkspace ? <Server size={20} /> : <Monitor size={20} />}
              </span>
              <div className="compact-env-title">
                <h3>{environment.display_name || "当前工作空间"}</h3>
                <p>
                  {detected
                    ? [capabilities.os, capabilities.architecture]
                        .filter(Boolean)
                        .join(" · ")
                    : "读取当前宿主的处理器、内存与加速设备"}
                </p>
              </div>
              <span className={`setup-badge ${detected ? "is-ready" : ""}`}>
                {probing ? "正在探测…" : detected ? "已探测" : "尚未探测"}
              </span>
            </header>

            <div className="environment-metrics-strip">
              <div className="env-metric-box">
                <Cpu size={15} />
                <div>
                  <span>计算核心</span>
                  <strong>
                    {detected ? `${capabilities.cpu_count} 线程` : "待探测"}
                  </strong>
                </div>
              </div>
              <div className="env-metric-box">
                <HardDrive size={15} />
                <div>
                  <span>系统内存</span>
                  <strong>
                    {capabilities.ram_mb
                      ? `${Math.round(capabilities.ram_mb / 1024)} GB`
                      : "—"}
                  </strong>
                </div>
              </div>
              <div className="env-metric-box">
                <Zap size={15} />
                <div>
                  <span>加速设备</span>
                  <strong>
                    {capabilities.gpu?.length
                      ? capabilities.gpu.join(", ")
                      : detected
                        ? "CPU"
                        : "待探测"}
                  </strong>
                </div>
              </div>
            </div>

            <div className="environment-meta-grid">
              <div className="env-meta-cell">
                <span>数据与实验工作区</span>
                <code>{environment.root || environment.home || "未提供"}</code>
              </div>
              <div className="env-meta-cell">
                <span>凭据与模型请求宿主</span>
                <strong>
                  {environment.credential_host ||
                    environment.model_request_host ||
                    "当前宿主"}
                </strong>
              </div>
            </div>
          </div>

          <div className="environment-safety compact-safety-card">
            <div className="compact-safety-row">
              <div className="compact-safety-copy">
                <div className="setup-section-heading">
                  <ShieldCheck size={16} className="accent-icon" />
                  <h3>执行权限</h3>
                </div>
                <p>选择实验子进程的运行方式。</p>
              </div>
              <div className="compact-safety-select">
                <Select
                  aria-label="执行安全模式"
                  value={execution}
                  disabled={disabled || probing}
                  onValueChange={onExecution}
                  options={[
                    {
                      value: "local-trusted",
                      label: "当前系统用户 · 可信算法库",
                      description: "使用当前账户权限运行受信任的科学计算代码",
                    },
                    {
                      value: "linux-bwrap",
                      label: "Linux Bubblewrap 沙箱隔离",
                      description: capabilities.bwrap
                        ? "已检测到 bwrap 命名空间隔离工具"
                        : "当前宿主未安装 bubblewrap",
                      disabled: !capabilities.bwrap,
                    },
                  ]}
                />
              </div>
            </div>
            <label className="setup-consent compact-consent">
              <input
                type="checkbox"
                disabled={disabled || probing}
                checked={confirmed}
                onChange={(e) => onConfirm(e.target.checked)}
              />
              <span>
                {execution === "local-trusted"
                  ? "允许在此工作空间运行已授权算法库提供的科学计算代码。"
                  : "允许在 Linux 隔离沙箱中运行科学计算代码，实验运行前仍需预检。"}
              </span>
            </label>
          </div>
        </div>
      )}
    </div>
  );
}
