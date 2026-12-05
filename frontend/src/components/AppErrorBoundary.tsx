import { Component, type ErrorInfo, type ReactNode } from "react";
import CiraLogo from "./CiraLogo";

type State = { error: Error | null };

export default class AppErrorBoundary extends Component<
  { children: ReactNode },
  State
> {
  state: State = { error: null };

  static getDerivedStateFromError(error: Error): State {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error("CIRA UI render boundary caught error:", error, info.componentStack);
  }

  render() {
    const { error } = this.state;
    if (!error) return this.props.children;
    return (
      <div
        role="alert"
        style={{
          minHeight: "100vh",
          display: "grid",
          placeContent: "center",
          justifyItems: "center",
          gap: "16px",
          padding: "24px",
          background: "var(--ground, #ffffff)",
          color: "var(--ink, #1e2723)",
          textAlign: "center",
        }}
      >
        <CiraLogo variant="compact" height={34} />
        <h1 style={{ fontSize: "18px", fontWeight: 600 }}>界面渲染遇到意外错误</h1>
        <p style={{ maxWidth: "520px", color: "var(--muted, #626c65)", fontSize: "13.5px", lineHeight: 1.6 }}>
          你的研究数据与后台实验均已安全保留。可尝试重新加载界面继续工作。
        </p>
        <pre
          style={{
            maxWidth: "600px",
            maxHeight: "140px",
            overflow: "auto",
            padding: "10px 14px",
            borderRadius: "8px",
            border: "1px solid var(--line, #dee4dd)",
            background: "var(--surface-subtle, #f3f8f5)",
            fontSize: "12px",
            textAlign: "left",
            whiteSpace: "pre-wrap",
            wordBreak: "break-word",
          }}
        >
          {error.message || String(error)}
        </pre>
        <button
          type="button"
          className="primary"
          style={{ padding: "8px 18px" }}
          onClick={() => window.location.reload()}
        >
          重新加载工作台
        </button>
      </div>
    );
  }
}
