import { displayName } from "../../lib/brand";
import { useEffect, useRef, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { ArrowLeft, ArrowRight, Check, LoaderCircle, X } from "lucide-react";
import CiraLogo from "../../components/CiraLogo";

const steps = ["角色", "环境", "算法库", "API"];

export default function SetupShell({
  step,
  direction,
  completed,
  busy,
  loading,
  onClose,
  onStep,
  onNext,
  onSkip,
  nextLabel,
  nextDisabled,
  children,
}: {
  step: number;
  direction: "right" | "left";
  completed: number[];
  busy: boolean;
  loading: boolean;
  onClose: () => void;
  onStep: (step: number) => void;
  onNext: () => void;
  onSkip: () => void;
  nextLabel: string;
  nextDisabled?: boolean;
  children: ReactNode;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const body = useRef<HTMLDivElement>(null);
  const previousFocus = useRef<HTMLElement | null>(null);
  useEffect(() => {
    previousFocus.current = document.activeElement as HTMLElement | null;
    const element = dialog.current;
    element?.showModal();
    return () => {
      element?.close();
      previousFocus.current?.focus();
    };
  }, []);
  useEffect(() => {
    body.current?.scrollTo({ top: 0 });
    if (!loading)
      body.current
        ?.querySelector<HTMLElement>("h2")
        ?.focus({ preventScroll: true });
  }, [step, loading]);

  return createPortal(
    <dialog
      ref={dialog}
      className="setup-dialog onboarding-shell"
      aria-labelledby="setup-title"
      onCancel={(event) => {
        event.preventDefault();
        if (!busy) onClose();
      }}
    >
      <header className="onboarding-topbar">
        <div className="onboarding-brand">
          <CiraLogo variant="compact" height={28} label={displayName} />
          <h1 id="setup-title" className="onboarding-sr-only">
            {displayName} 研究工作空间设置
          </h1>
        </div>
        <nav className="onboarding-step-nav" aria-label="设置进度">
          {steps.map((title, index) => (
            <button
              type="button"
              key={title}
              className={`${step === index ? "is-current" : ""} ${completed.includes(index) ? "is-complete" : ""}`}
              aria-current={step === index ? "step" : undefined}
              disabled={busy || loading}
              onClick={() => onStep(index)}
            >
              {completed.includes(index) && step !== index ? (
                <Check size={12} aria-hidden="true" />
              ) : (
                <span aria-hidden="true">{index + 1}.</span>
              )}
              {title}
            </button>
          ))}
        </nav>
        <button
          type="button"
          className="icon-button onboarding-close"
          disabled={busy}
          aria-label="关闭设置，保留已保存的内容"
          onClick={onClose}
        >
          <X size={18} aria-hidden="true" />
        </button>
      </header>
      <div className="onboarding-canvas">
        <div ref={body} className="onboarding-scroll" aria-busy={loading}>
          <section
            key={step}
            className={`onboarding-stage enter-${direction} onboarding-step-${step + 1}`}
            aria-label={steps[step]}
          >
            {children}
          </section>
        </div>
        <footer className="onboarding-footer">
          <button
            type="button"
            className="setup-back"
            disabled={step === 0 || busy || loading}
            onClick={() => onStep(step - 1)}
          >
            <ArrowLeft size={15} aria-hidden="true" />
            上一步
          </button>
          <div
            className="onboarding-dots"
            aria-label={`步骤 ${step + 1}，共 4 步`}
          >
            {steps.map((title, index) => (
              <span
                key={title}
                aria-hidden="true"
                className={
                  index === step ? "is-current" : index < step ? "is-past" : ""
                }
              />
            ))}
          </div>
          <div className="setup-footer-end">
            <button
              type="button"
              className="setup-skip"
              disabled={busy || loading}
              onClick={onSkip}
            >
              稍后配置
            </button>
            <button
              type="button"
              className="primary setup-next"
              disabled={busy || loading || nextDisabled}
              onClick={onNext}
            >
              {busy ? (
                <LoaderCircle
                  size={15}
                  className="spinner"
                  aria-hidden="true"
                />
              ) : null}
              {nextLabel}
              {!busy && <ArrowRight size={15} aria-hidden="true" />}
            </button>
          </div>
        </footer>
      </div>
    </dialog>,
    document.body,
  );
}
