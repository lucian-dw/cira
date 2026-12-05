import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { ArrowUp, Quote, X } from "lucide-react";
import "./textQuotes.css";

const excluded = "button,input,textarea,select,[contenteditable],[aria-hidden=true],.katex-mathml";
const blocks = new Set(["P", "DIV", "LI", "PRE", "BLOCKQUOTE", "H1", "H2", "H3", "H4", "H5", "H6", "TR"]);

function element(node: Node) { return node.nodeType === 1 ? node as Element : node.parentElement; }

/** Extract visible selected text, retaining paragraphs but omitting Markdown controls. */
export function selectedQuote(sid: string): { text: string; range: Range } | null {
  const selection = window.getSelection();
  if (!selection || selection.isCollapsed || selection.rangeCount !== 1) return null;
  const range = selection.getRangeAt(0);
  const start = element(range.startContainer), end = element(range.endContainer);
  const source = start?.closest("[data-quote-source=true]");
  if (!source || end?.closest("[data-quote-source=true]") !== source
      || source.closest("[data-quote-session]")?.getAttribute("data-quote-session") !== sid
      || start?.closest(excluded) || end?.closest(excluded)) return null;
  const walk = (node: Node): string => {
    if (node.nodeType === 3) return node.textContent ?? "";
    if (node.nodeType !== 1 && node.nodeType !== 11) return "";
    if (node instanceof Element && node.matches(excluded)) return "";
    const content = Array.from(node.childNodes).map(walk).join("");
    if (node instanceof Element) {
      if (node.tagName === "BR") return "\n";
      if (node.tagName === "TD" || node.tagName === "TH") return content + "\t";
      if (blocks.has(node.tagName)) return "\n" + content + "\n";
    }
    return content;
  };
  const text = walk(range.cloneContents()).replace(/\n{3,}/g, "\n\n").replace(/^\n+|\n+$/g, "");
  return text.trim() ? { text, range: range.cloneRange() } : null;
}

type Excerpt = { text: string; range: Range; left: number; top: number; width: number };

export function QuoteSelection({ sessionId, disabled, onAdd }: {
  sessionId: string; disabled: boolean; onAdd: (text: string, comment: string) => void;
}) {
  const [excerpt, setExcerpt] = useState<Excerpt | null>(null);
  const [editing, setEditing] = useState(false);
  const [comment, setComment] = useState("");
  const popup = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLTextAreaElement>(null);
  const editingRef = useRef(editing);
  editingRef.current = editing;
  const close = () => { setExcerpt(null); setEditing(false); setComment(""); };

  useEffect(() => {
    close();
    if (disabled) return;
    let timer: ReturnType<typeof setTimeout>;
    let captured = false;
    const inspect = () => {
      if (editingRef.current || captured) return;
      const selected = selectedQuote(sessionId);
      if (!selected) { setExcerpt(null); return; }
      const rect = selected.range.getBoundingClientRect();
      if (rect.bottom < 0 || rect.top > window.innerHeight) { setExcerpt(null); return; }
      const width = Math.min(360, window.innerWidth - 24);
      // Stream rendering can replace selected DOM nodes. Keep this text snapshot
      // until the user makes another gesture, rather than following DOM mutations.
      captured = true;
      setExcerpt({ ...selected, width,
        left: Math.max(12, Math.min(rect.left, window.innerWidth - width - 12)),
        top: Math.max(12, rect.bottom + 48 <= window.innerHeight ? rect.bottom + 8 : rect.top - 44),
      });
    };
    const changed = (event: Event) => {
      if (event.type !== 'selectionchange') captured = false;
      if (captured || editingRef.current) return;
      clearTimeout(timer);
      if (event.type === 'selectionchange') timer = setTimeout(inspect, 70);
      else inspect();
    };
    const outside = (event: PointerEvent) => {
      if (popup.current?.contains(event.target as Node)) return;
      captured = false;
      clearTimeout(timer);
      close();
    };
    const key = (event: KeyboardEvent) => { if (event.key === "Escape") { captured = false; close(); } };
    const moved = (event: Event) => {
      if (!popup.current?.contains(event.target as Node)) { captured = false; close(); }
    };
    document.addEventListener("selectionchange", changed);
    document.addEventListener("pointerup", changed);
    document.addEventListener("keyup", changed);
    document.addEventListener("pointerdown", outside);
    document.addEventListener("keydown", key);
    // User scroll gestures dismiss; automatic streaming scroll must not cancel a quote.
    document.addEventListener("wheel", moved, true);
    document.addEventListener("touchmove", moved, true);
    window.addEventListener("resize", moved);
    return () => {
      clearTimeout(timer);
      document.removeEventListener("selectionchange", changed);
      document.removeEventListener("pointerup", changed);
      document.removeEventListener("keyup", changed);
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("keydown", key);
      document.removeEventListener("wheel", moved, true);
      document.removeEventListener("touchmove", moved, true);
      window.removeEventListener("resize", moved);
    };
  }, [sessionId, disabled]);

  useEffect(() => { if (editing) input.current?.focus({ preventScroll: true }); }, [editing]);
  useLayoutEffect(() => {
    if (!excerpt || !popup.current) return;
    const height = popup.current.getBoundingClientRect().height;
    const top = Math.max(12, Math.min(excerpt.top, window.innerHeight - height - 12));
    if (top !== excerpt.top) setExcerpt({ ...excerpt, top });
  }, [excerpt, editing]);

  if (!excerpt || disabled) return null;
  const add = () => {
    onAdd(excerpt.text, comment);
    window.getSelection()?.removeAllRanges();
    close();
  };
  return createPortal(<div ref={popup} className="text-quotes-popup"
    style={{ left: excerpt.left, top: excerpt.top, maxWidth: excerpt.width }}>
    {!editing ? <button type="button" className="text-quotes-trigger"
      onPointerDown={event => event.preventDefault()}
      onClick={() => { setComment(""); setEditing(true); }}><Quote size={14} aria-hidden="true" />引用文本</button>
      : <div className="text-quotes-editor" role="dialog" aria-label="添加文本引用">
        <div className="text-quotes-editor-source">{excerpt.text}</div>
        <label className="sr-only" htmlFor="text-quote-comment">可选评论</label>
        <textarea ref={input} id="text-quote-comment" placeholder="添加可选评论…" value={comment}
          onChange={event => setComment(event.target.value)} rows={2}
          onKeyDown={event => {
            if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing && event.keyCode !== 229) {
              event.preventDefault(); add();
            }
          }} />
        <div className="text-quotes-editor-actions">
          <span>Enter 添加 · Shift+Enter 换行</span>
          <button type="button" aria-label="取消引用" onClick={close}><X size={15} aria-hidden="true" /></button>
          <button type="button" className="text-quotes-add" aria-label="添加引用" onClick={add}><ArrowUp size={17} aria-hidden="true" /></button>
        </div>
      </div>}
  </div>, document.body);
}
