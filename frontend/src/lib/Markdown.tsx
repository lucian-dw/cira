import { memo, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import ImagePreview from "../components/ImagePreview";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import katex from "katex";
import { Copy, Check } from "lucide-react";
import { remarkResults, type References } from "./resultPresentation";
import { remarkLegacyMath, remarkMathState } from "./mathSyntax";
import { remarkWebCitations, type WebCitationBundle, type WebCitationItem } from "./webCitations";
import { WebCitationSup } from "../features/conversation/WebCitationWidgets";
export { normalizeMath } from "./mathSyntax";

export async function copyText(text: string) {
  try { await navigator.clipboard.writeText(text); return; } catch { /* local WebView fallback */ }
  const focus = document.activeElement as HTMLElement | null;
  const selection = document.getSelection();
  const ranges = selection ? Array.from({ length: selection.rangeCount }, (_, i) => selection.getRangeAt(i).cloneRange()) : [];
  const area = document.createElement("textarea");
  area.value = text; area.setAttribute("aria-label", "复制内容");
  Object.assign(area.style, { position: "fixed", opacity: "0", top: "0", left: "0" });
  (document.querySelector("dialog[open]") ?? document.body).append(area);
  try {
    area.focus(); area.select();
    if (!document.execCommand("copy")) throw new Error("复制失败，请选择文本后复制");
  } finally {
    area.remove(); focus?.focus({ preventScroll: true });
    if (selection) { selection.removeAllRanges(); ranges.forEach((r) => selection.addRange(r)); }
  }
}

export function CopyButton({
  text,
  label = "复制",
  buttonText,
  className = "",
}: {
  text: string;
  label?: string;
  /** Optional visible text shown next to the icon (transitions to "已复制" on copy). */
  buttonText?: string;
  className?: string;
}) {
  const [copied, setCopied] = useState(false);
  const [error, setError] = useState("");
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  useEffect(() => () => { if (timer.current) clearTimeout(timer.current); }, []);
  const hasLabel = Boolean(buttonText);
  const classes = [
    hasLabel ? "copy-button has-label" : "icon-button copy-button",
    copied ? "is-copied" : "",
    className,
  ]
    .filter(Boolean)
    .join(" ");
  return (
    <button
      type="button"
      className={classes}
      aria-label={error || (copied ? "已复制" : label)}
      title={error || (copied ? "已复制" : label)}
      onClick={async () => {
        try {
          await copyText(text);
          setError("");
          setCopied(true);
          if (timer.current) clearTimeout(timer.current);
          timer.current = setTimeout(() => setCopied(false), 1500);
        } catch (e) {
          setCopied(false);
          setError(String(e));
        }
      }}
    >
      {copied ? (
        <Check size={hasLabel ? 13 : 14} aria-hidden="true" />
      ) : (
        <Copy size={hasLabel ? 13 : 14} aria-hidden="true" />
      )}
      {hasLabel && (
        <span className="copy-button-label">
          {copied ? "已复制" : buttonText}
        </span>
      )}
      <span className="sr-only" aria-live="polite">
        {copied ? "已复制" : ""}
      </span>
    </button>
  );
}

export function MathTex({
  tex,
  display = false,
  className = "",
  pending = false,
  source,
}: {
  tex: string;
  display?: boolean;
  className?: string;
  pending?: boolean;
  source?: string;
}) {
  const scrollRef = useRef<HTMLSpanElement>(null);
  const [scrollFade, setScrollFade] = useState({ left: false, right: false });

  const result = useMemo(() => {
    if (pending) return { html: "", error: "" };
    try {
      return {
        html: katex.renderToString(tex, {
          displayMode: display,
          throwOnError: true,
          strict: "ignore",
          trust: false,
          output: "htmlAndMathml",
          maxExpand: 1000,
          maxSize: 20,
        }),
        error: "",
      };
    } catch {
      return { html: "", error: "公式源码" };
    }
  }, [tex, display, pending]);

  useEffect(() => {
    if (!display || pending || result.error) return;
    const el = scrollRef.current;
    if (!el) return;
    const update = () => {
      const maxScroll = el.scrollWidth - el.clientWidth;
      const nextLeft = el.scrollLeft > 2;
      const nextRight = maxScroll > 2 && el.scrollLeft < maxScroll - 2;
      setScrollFade((prev) =>
        prev.left === nextLeft && prev.right === nextRight
          ? prev
          : { left: nextLeft, right: nextRight },
      );
    };
    update();
    el.addEventListener("scroll", update, { passive: true });
    let observer: ResizeObserver | undefined;
    if (typeof ResizeObserver !== "undefined") {
      observer = new ResizeObserver(update);
      observer.observe(el);
    }
    return () => {
      el.removeEventListener("scroll", update);
      observer?.disconnect();
    };
  }, [display, pending, result.html, result.error]);

  if (!tex && !pending) return null;
  return (
    <span
      className={`math-tex ${display ? "math-tex-block" : "math-tex-inline"} ${pending ? "math-is-pending" : ""} ${className}`}
      data-math-state={pending ? "pending" : result.error ? "source" : "rendered"}
    >
      {pending ? (
        <span className="math-pending" role="status" aria-label="公式生成中">
          <span className="math-status shimmer-text">公式排版中…</span>
          <code>{source || tex}</code>
        </span>
      ) : result.error ? (
        <span className="math-fallback" title="公式以原始 LaTeX 展示">
          <code>{source || tex}</code>
        </span>
      ) : display ? (
        <span
          className="math-scroll-wrap"
          data-scroll-left={scrollFade.left ? "true" : undefined}
          data-scroll-right={scrollFade.right ? "true" : undefined}
        >
          <span
            ref={scrollRef}
            className="math-scroll"
            dangerouslySetInnerHTML={{ __html: result.html }}
          />
        </span>
      ) : (
        <span
          className="math-scroll"
          dangerouslySetInnerHTML={{ __html: result.html }}
        />
      )}
      {display && !pending && (
        <span className="math-tools">
          <CopyButton text={tex} label="复制 LaTeX 公式" />
        </span>
      )}
    </span>
  );
}

function CodeBlock({ children }: { children?: ReactNode }) {
  const element = children as { props?: { children?: string; className?: string; [key: string]: any } };
  const props = element?.props ?? {};
  const text = String(props.children ?? "");
  if (String(props.className ?? "").includes("math-display")) {
    return (
      <MathTex
        tex={text.replace(/\n$/, "")}
        display
        pending={props["data-math-state"] === "pending"}
        source={props["data-math-source"]}
      />
    );
  }
  const language =
    String(props.className ?? "")
      .replace(/^language-/, "")
      .trim() || "code";
  return (
    <div className="code-block">
      <div className="code-toolbar">
        <span className="code-lang">{language}</span>
        <CopyButton text={text} label="复制代码" buttonText="复制" />
      </div>
      <pre>{children}</pre>
    </div>
  );
}

/** Full-document parsing preserves reference definitions and list/container context. */
function useStreamingText(text: string, streaming: boolean) {
  const [frame, setFrame] = useState(text);
  const latest = useRef(text); latest.current = text;
  const pending = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  useEffect(() => {
    if (!streaming) {
      if (pending.current) clearTimeout(pending.current); pending.current = undefined;
      setFrame(text); return;
    }
    if (pending.current === undefined) pending.current = setTimeout(() => { pending.current = undefined; setFrame(latest.current); }, 40);
  }, [text, streaming]);
  useEffect(() => () => { if (pending.current) clearTimeout(pending.current); }, []);
  return streaming ? frame : text;
}

function safeUrl(url: string) {
  if (/^https?:\/\//i.test(url) || /^mailto:/i.test(url) || /^\/api\//.test(url) || /^#/.test(url)) return url;
  if (/^evidence:(?:\/\/)?[a-z][a-z0-9_-]*\/[A-Za-z0-9%._~!$&'()*+,;=:@/-]+$/i.test(url)) return url;
  return "";
}

function MarkdownView({
  text,
  onEvidence,
  references,
  webCitations,
  activeCitationIndex = null,
  onCitationHover,
  onCitationSnapshot,
  sessionId,
  documentPath = "",
  onProjectReport,
  streaming = false,
  formulaStyle = "accent",
}: {
  sessionId?: string;
  documentPath?: string;
  onProjectReport?: (path: string) => void;
  text: string;
  onEvidence?: (url: string) => void;
  references?: References;
  webCitations?: WebCitationBundle;
  activeCitationIndex?: number | null;
  onCitationHover?: (index: number | null) => void;
  onCitationSnapshot?: (item: WebCitationItem) => void;
  streaming?: boolean;
  formulaStyle?: "accent" | "plain";
}) {
  const source = useStreamingText(text, streaming);
  const plugins = useMemo(
    () =>
      [
        remarkGfm,
        remarkMath,
        remarkLegacyMath,
        [remarkMathState, { streaming }],
        [remarkResults, { references }],
        [remarkWebCitations, { citations: webCitations }],
      ] as any,
    [references, streaming, webCitations],
  );
  const components = useMemo(() => ({
    pre: CodeBlock,
    code: ({ node: _node, className, children, ...props }: any) => /(?:^|\s)language-math(?:\s|$)/.test(className ?? "")
      ? <MathTex tex={String(children ?? "").replace(/\n$/, "")} display={String(className).includes("math-display")}
          pending={props["data-math-state"] === "pending"} source={props["data-math-source"]} />
      : <code className={className}>{children}</code>,
    table: ({ children }: any) => <div className="markdown-table" tabIndex={0} role="region" aria-label="内容表格"><table>{children}</table></div>,
    th: ({ children, ...props }: any) => { const { node: _node, ...rest } = props; return <th {...rest} scope="col">{children}</th>; },
    a: ({ href, children, ...props }: any) => {
      const citeIdx = Number(props["data-web-citation"]);
      if (Number.isInteger(citeIdx) && citeIdx > 0 && webCitations?.byIndex[citeIdx]) {
        return (
          <WebCitationSup
            item={webCitations.byIndex[citeIdx]}
            highlighted={activeCitationIndex === citeIdx}
            onHover={onCitationHover}
            onOpenSnapshot={onCitationSnapshot}
          />
        );
      }
      return href?.startsWith("project-report:") && onProjectReport
        ? <button type="button" className="text-link" onClick={() => onProjectReport(href.slice(15))}>{children}</button>
        : href?.startsWith("evidence:")
        ? onEvidence ? <button type="button" className="text-link evidence-link" title={href} onClick={() => onEvidence(href)}>{children}</button>
          : <span className="evidence-unavailable" title={href}>{children}</span>
        : !href ? <span>{children}</span>
        : /^\/api\/sessions\/[^/]+\/project-download\?/.test(href) ? <a href={href} download>{children}</a>
        : <a href={href} target={href?.startsWith("#") ? undefined : "_blank"} rel="noreferrer noopener">{children}</a>;
    },
    img: ({ src, alt }: any) => typeof src === "string" && src.startsWith("/api/")
      ? <ImagePreview src={src} title={alt || "实验图片"} /> : <span>{alt || "外部图片"}</span>,
  }), [onEvidence, onProjectReport, webCitations, activeCitationIndex, onCitationHover, onCitationSnapshot]);
  return <div className="markdown" data-streaming={streaming || undefined} data-formula-style={formulaStyle} aria-busy={streaming}>
    <ReactMarkdown remarkPlugins={plugins} skipHtml urlTransform={(url, key) => {
      if (sessionId && !/^([a-z][a-z\d+.-]*:|[/\\])/i.test(url)) {
        try {
          const directory = documentPath.slice(0, documentPath.lastIndexOf("/") + 1);
          const path = directory + decodeURIComponent(url);
          if (key === "src" && /\.(png|jpe?g)$/i.test(path))
            return `/api/sessions/${encodeURIComponent(sessionId)}/project-image?${new URLSearchParams({ path })}`;
          if (key === "href" && /\.(py|csv|png|jpe?g)$/i.test(path))
            return `/api/sessions/${encodeURIComponent(sessionId)}/project-download?${new URLSearchParams({ path })}`;
          if (key === "href" && onProjectReport && /\.md$/i.test(path)) return "project-report:" + path;
        } catch { return ""; }
      }
      return safeUrl(url);
    }} components={components}>{source}</ReactMarkdown>
  </div>;
}

export default memo(MarkdownView);
