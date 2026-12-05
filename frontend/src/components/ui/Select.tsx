import { useEffect, useId, useLayoutEffect, useRef, useState, type AriaAttributes } from "react";
import { createPortal } from "react-dom";
import { Check, ChevronDown } from "lucide-react";

export type SelectOption = {
  value: string;
  label: string;
  description?: string;
  disabled?: boolean;
};
export type SelectProps = AriaAttributes & {
  value: string;
  onValueChange: (value: string) => void;
  options: SelectOption[];
  id?: string;
  name?: string;
  disabled?: boolean;
  placeholder?: string;
  className?: string;
  title?: string;
};

/** Select-only combobox. Focus stays on the trigger; the popup never steals Tab order.
 * Portal inside an active dialog so it remains in the same browser top layer. */
export default function Select({
  value, onValueChange, options, id, name, disabled = false,
  placeholder = "请选择", className = "", title, ...aria
}: SelectProps) {
  const uid = useId().replaceAll(":", "");
  const listId = `${uid}-options`;
  const trigger = useRef<HTMLButtonElement>(null);
  const popup = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  // Pointer hover may end while the logical keyboard/ARIA position stays valid.
  const [highlightSource, setHighlightSource] = useState<"pointer" | "keyboard" | null>(null);
  const [position, setPosition] = useState({ left: 0, top: 0, width: 240, maxHeight: 320 });
  const [placement, setPlacement] = useState<"top" | "bottom">("bottom");
  const [container, setContainer] = useState<Element | null>(null);
  const search = useRef({ text: "", time: 0 });
  const selected = options.find((o) => o.value === value);
  const selectable = options.map((o, index) => o.disabled ? -1 : index).filter((i) => i >= 0);
  const computePlacement = (r: DOMRect): "top" | "bottom" => {
    const margin = 12;
    const below = window.innerHeight - r.bottom - margin - 6;
    const above = r.top - margin - 6;
    return below < 180 && above > below ? "top" : "bottom";
  };
  const positionPopup = () => {
    if (!trigger.current) return;
    const r = trigger.current.getBoundingClientRect();
    const margin = 12;
    const width = Math.min(Math.max(r.width, 220), window.innerWidth - margin * 2);
    const below = window.innerHeight - r.bottom - margin - 6;
    const above = r.top - margin - 6;
    const nextPlacement = computePlacement(r);
    const up = nextPlacement === "top";
    const maxHeight = Math.max(60, Math.min(320, up ? above : below));
    const actualHeight = Math.min(popup.current?.scrollHeight ?? 320, maxHeight);
    setPlacement(nextPlacement);
    setPosition({
      left: Math.max(margin, Math.min(r.left, window.innerWidth - width - margin)),
      top: up ? Math.max(margin, r.top - actualHeight - 6) : r.bottom + 6,
      width, maxHeight,
    });
  };
  const show = (direction = 1, fromKeyboard = false) => {
    if (disabled || !selectable.length) return;
    if (trigger.current) {
      setPlacement(computePlacement(trigger.current.getBoundingClientRect()));
    }
    const index = options.findIndex((o) => o.value === value && !o.disabled);
    setActive(index >= 0 ? index : direction < 0 ? selectable.at(-1)! : selectable[0]);
    setHighlightSource(fromKeyboard ? "keyboard" : null);
    setContainer(trigger.current?.closest("dialog") ?? document.body);
    setOpen(true);
  };
  const choose = (index: number) => {
    const option = options[index];
    if (!option || option.disabled) return;
    onValueChange(option.value);
    setOpen(false);
    trigger.current?.focus();
  };
  const move = (direction: number) => {
    setHighlightSource("keyboard");
    const at = selectable.indexOf(active);
    setActive(selectable[(at + direction + selectable.length) % selectable.length] ?? -1);
  };
  useLayoutEffect(() => { if (open) positionPopup(); }, [open, options.length]);
  useEffect(() => {
    if (disabled) setOpen(false);
  }, [disabled]);
  useEffect(() => {
    if (!open) return;
    if (!selectable.length) { setOpen(false); return; }
    if (!options[active] || options[active].disabled) setActive(selectable[0]);
  }, [open, options, active]);
  useEffect(() => {
    if (!open) return;
    const dismiss = (event: PointerEvent) => {
      const target = event.target as Node;
      if (!trigger.current?.contains(target) && !popup.current?.contains(target)) setOpen(false);
    };
    const reposition = () => positionPopup();
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        setOpen(false);
        trigger.current?.focus();
      }
    };
    document.addEventListener("pointerdown", dismiss, true);
    document.addEventListener("keydown", escape, true);
    window.addEventListener("resize", reposition);
    window.addEventListener("scroll", reposition, true);
    return () => {
      document.removeEventListener("pointerdown", dismiss, true);
      document.removeEventListener("keydown", escape, true);
      window.removeEventListener("resize", reposition);
      window.removeEventListener("scroll", reposition, true);
    };
  }, [open]);
  useEffect(() => {
    if (open && active >= 0) document.getElementById(`${uid}-option-${active}`)?.scrollIntoView({ block: "nearest", behavior: "instant" });
  }, [active, open, uid]);
  return (
    <>
      {name && <input type="hidden" name={name} value={value} />}
      <button
        {...aria}
        type="button"
        ref={trigger}
        id={id}
        role="combobox"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={open ? listId : undefined}
        aria-activedescendant={open && active >= 0 ? `${uid}-option-${active}` : undefined}
        disabled={disabled}
        title={title}
        className={`ui-select ${open ? "is-open" : ""} ${className}`}
        onClick={() => open ? setOpen(false) : show()}
        onBlur={(e) => { if (!popup.current?.contains(e.relatedTarget as Node)) setOpen(false); }}
        onKeyDown={(event) => {
          const key = event.key;
          if (key === "Tab") { setOpen(false); return; }
          if (key === "ArrowDown" || key === "ArrowUp") {
            event.preventDefault();
            if (open) move(key === "ArrowDown" ? 1 : -1);
            else show(key === "ArrowDown" ? 1 : -1, true);
          } else if (key === "Home" || key === "End") {
            if (!open) return;
            event.preventDefault();
            setHighlightSource("keyboard");
            setActive(key === "Home" ? selectable[0] : selectable.at(-1)!);
          } else if (key === "Enter" || key === " ") {
            event.preventDefault();
            if (open) choose(active); else show(1, true);
          } else if (key.length === 1 && !event.ctrlKey && !event.metaKey && !event.altKey && !event.nativeEvent.isComposing) {
            const now = Date.now();
            const text = (now - search.current.time < 700 ? search.current.text : "") + key.toLocaleLowerCase();
            search.current = { text, time: now };
            const index = options.findIndex((o) => !o.disabled && o.label.toLocaleLowerCase().startsWith(text));
            if (index >= 0) {
              if (!open) show(1, true);
              setHighlightSource("keyboard");
              setActive(index);
            }
          }
        }}
      >
        <span className={!selected ? "ui-select-placeholder" : undefined}>{selected?.label ?? (value || placeholder)}</span>
        <ChevronDown size={15} aria-hidden="true" />
      </button>
      {open && container && createPortal(
        <div
          ref={popup}
          className="ui-select-popup"
          data-placement={placement}
          role="listbox"
          id={listId}
          aria-label={aria["aria-label"] ?? "选项"}
          style={position}
          onPointerDown={(e) => e.preventDefault()}
        >
          {options.map((option, index) => (
            <div
              role="option"
              id={`${uid}-option-${index}`}
              key={option.value}
              aria-selected={option.value === value}
              aria-disabled={option.disabled || undefined}
              className={`ui-select-option ${highlightSource && active === index ? "is-active" : ""}`}
              onPointerMove={() => {
                if (option.disabled) return;
                setActive(index);
                setHighlightSource("pointer");
              }}
              onPointerLeave={() => setHighlightSource((source) => source === "pointer" ? null : source)}
              onClick={() => choose(index)}
            >
              <span className="ui-select-option-copy"><span>{option.label}</span>{option.description && <small>{option.description}</small>}</span>
              {option.value === value && <Check size={16} aria-hidden="true" />}
            </div>
          ))}
        </div>, container,
      )}
    </>
  );
}
