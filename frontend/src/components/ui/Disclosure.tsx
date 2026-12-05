import { useCallback, useId, useState, type AriaRole, type ReactNode } from "react";

export type DisclosureTriggerProps = {
  type: "button";
  id: string;
  "aria-expanded": boolean;
  "aria-controls": string;
  disabled?: boolean;
  onClick: () => void;
};

export type DisclosureTriggerRenderArgs = {
  open: boolean;
  toggle: () => void;
  panelId: string;
  triggerId: string;
  buttonProps: DisclosureTriggerProps;
};

export type DisclosurePanelProps = {
  id?: string;
  open: boolean;
  className?: string;
  contentClassName?: string;
  role?: AriaRole;
  labelledBy?: string;
  children: ReactNode;
};

export type DisclosureProps = {
  /** Optional id for the outer root element (and prefix for generated ARIA ids). */
  id?: string;
  /** Explicit id for the disclosed panel (defaults to `${id ?? generated}-panel`). */
  panelId?: string;
  /** Controlled open state. Leave undefined for uncontrolled mode. */
  open?: boolean;
  /** Initial open state in uncontrolled mode. */
  defaultOpen?: boolean;
  /** Callback invoked whenever the disclosure toggles. */
  onOpenChange?: (open: boolean) => void;
  /** Prevents toggling when true. */
  disabled?: boolean;
  /**
   * Disclosure trigger content (rendered inside a semantic `<button type="button">`)
   * or a render function receiving `{ open, toggle, panelId, triggerId, buttonProps }`.
   */
  trigger?: ReactNode | ((args: DisclosureTriggerRenderArgs) => ReactNode);
  /** Optional native title attribute when using the built-in trigger button. */
  triggerTitle?: string;
  /** Optional className for the built-in trigger button. */
  triggerClassName?: string;
  /** Optional className for the outer root wrapper. */
  className?: string;
  /** Optional className for the collapsing grid wrapper (`.ui-disclosure.collapse-wrapper`). */
  panelClassName?: string;
  /** Optional className for the inner overflow-hidden wrapper (`.ui-disclosure-inner.collapse-inner`). */
  contentClassName?: string;
  /** Optional ARIA role on the disclosed panel (e.g. `"region"`). */
  panelRole?: AriaRole;
  children: ReactNode;
};

/**
 * Low-level interruptible CSS Grid (`0fr -> 1fr`) disclosure panel.
 * Emits both `.ui-disclosure` and `.collapse-wrapper` classes (plus `.is-open` / `.open`)
 * so `Conversation.tsx` `revealStep()` `getAnimations()` detection works identically.
 */
export function DisclosurePanel({
  id,
  open,
  className = "",
  contentClassName = "",
  role,
  labelledBy,
  children,
}: DisclosurePanelProps) {
  return (
    <div
      id={id}
      role={role}
      aria-labelledby={labelledBy}
      aria-hidden={!open}
      inert={!open}
      data-state={open ? "open" : "closed"}
      className={
        `ui-disclosure collapse-wrapper${open ? " is-open open" : ""}` +
        (className ? ` ${className}` : "")
      }
    >
      <div
        className={
          "ui-disclosure-inner collapse-inner" +
          (contentClassName ? ` ${contentClassName}` : "")
        }
      >
        {children}
      </div>
    </div>
  );
}

/**
 * Accessible, interruptible disclosure primitive using CSS Grid `0fr -> 1fr` transitions.
 * Supports both controlled (`open` + `onOpenChange`) and uncontrolled (`defaultOpen`) usage.
 */
export function Disclosure({
  id,
  panelId,
  open,
  defaultOpen = false,
  onOpenChange,
  disabled = false,
  trigger,
  triggerTitle,
  triggerClassName = "",
  className = "",
  panelClassName = "",
  contentClassName = "",
  panelRole,
  children,
}: DisclosureProps) {
  const generatedId = useId().replaceAll(":", "");
  const [uncontrolledOpen, setUncontrolledOpen] = useState(defaultOpen);
  const isControlled = open !== undefined;
  const isOpen = isControlled ? open : uncontrolledOpen;

  const baseId = id ?? `disclosure-${generatedId}`;
  const resolvedTriggerId = `${baseId}-trigger`;
  const resolvedPanelId = panelId ?? `${baseId}-panel`;

  const toggle = useCallback(() => {
    if (disabled) return;
    const next = !isOpen;
    if (!isControlled) {
      setUncontrolledOpen(next);
    }
    onOpenChange?.(next);
  }, [disabled, isControlled, isOpen, onOpenChange]);

  const buttonProps: DisclosureTriggerProps = {
    type: "button",
    id: resolvedTriggerId,
    "aria-expanded": isOpen,
    "aria-controls": resolvedPanelId,
    disabled: disabled || undefined,
    onClick: toggle,
  };

  const renderedTrigger =
    typeof trigger === "function"
      ? trigger({
          open: isOpen,
          toggle,
          panelId: resolvedPanelId,
          triggerId: resolvedTriggerId,
          buttonProps,
        })
      : trigger !== undefined && trigger !== null
        ? (
            <button
              {...buttonProps}
              title={triggerTitle}
              className={
                "ui-disclosure-trigger" +
                (triggerClassName ? ` ${triggerClassName}` : "")
              }
            >
              {trigger}
            </button>
          )
        : null;

  return (
    <div
      id={id}
      data-state={isOpen ? "open" : "closed"}
      className={className || undefined}
    >
      {renderedTrigger}
      <DisclosurePanel
        id={resolvedPanelId}
        open={isOpen}
        className={panelClassName}
        contentClassName={contentClassName}
        role={panelRole}
        labelledBy={renderedTrigger ? resolvedTriggerId : undefined}
      >
        {children}
      </DisclosurePanel>
    </div>
  );
}

export default Disclosure;
