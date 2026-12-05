import { ArrowUpRight, BookOpen, Code2, FileText, Globe } from "lucide-react";
import type { WebCitationItem, WebCitationKind } from "../../lib/webCitations";

function CitationKindIcon({
  kind,
  size = 11,
}: {
  kind: WebCitationKind;
  size?: number;
}) {
  if (kind === "paper") return <BookOpen size={size} aria-hidden="true" />;
  if (kind === "code") return <Code2 size={size} aria-hidden="true" />;
  return <Globe size={size} aria-hidden="true" />;
}

function CitationPreviewCard({
  item,
  onOpenSnapshot,
}: {
  item: WebCitationItem;
  onOpenSnapshot?: (item: WebCitationItem) => void;
}) {
  const hasSnapshot = !!(item.artifactId && onOpenSnapshot);
  if (!hasSnapshot) {
    return (
      <a
        href={item.url}
        target="_blank"
        rel="noreferrer noopener"
        tabIndex={-1}
        className="web-cite-popover"
        aria-label={`打开原文 [${item.index}]：${item.title}`}
      >
        <span className="web-cite-popover-head">
          <span className="web-cite-popover-num">[{item.index}]</span>
          <span className="web-cite-popover-meta">
            <CitationKindIcon kind={item.kind} size={11} />
            <span>{item.meta || item.host}</span>
          </span>
          <ArrowUpRight size={11} className="web-cite-popover-arrow" aria-hidden="true" />
        </span>
        <span className="web-cite-popover-title">{item.title}</span>
      </a>
    );
  }
  return (
    <div className="web-cite-popover is-rich">
      <a
        href={item.url}
        target="_blank"
        rel="noreferrer noopener"
        className="web-cite-popover-link"
        aria-label={`打开原文 [${item.index}]：${item.title}`}
      >
        <span className="web-cite-popover-head">
          <span className="web-cite-popover-num">[{item.index}]</span>
          <span className="web-cite-popover-meta">
            <CitationKindIcon kind={item.kind} size={11} />
            <span>{item.meta || item.host}</span>
          </span>
          <ArrowUpRight size={11} className="web-cite-popover-arrow" aria-hidden="true" />
        </span>
        <span className="web-cite-popover-title">{item.title}</span>
      </a>
      <button
        type="button"
        className="web-cite-popover-snap"
        onClick={(e) => {
          e.preventDefault();
          e.stopPropagation();
          onOpenSnapshot(item);
        }}
      >
        <FileText size={10} aria-hidden="true" />
        <span>
          查看已存片段
          {typeof item.offset === "number" && item.offset > 0 ? ` · offset ${item.offset}` : ""}
        </span>
      </button>
    </div>
  );
}

/**
 * Academic superscript citation badge rendered inline inside Markdown prose (`[1](URL)`).
 * Hovering/focusing displays a clickable source preview card and highlights the matching footer pill.
 */
export function WebCitationSup({
  item,
  highlighted,
  onHover,
  onOpenSnapshot,
}: {
  item: WebCitationItem;
  highlighted: boolean;
  onHover?: (index: number | null) => void;
  onOpenSnapshot?: (item: WebCitationItem) => void;
}) {
  return (
    <span
      className="web-cite-anchor"
      onMouseEnter={() => onHover?.(item.index)}
      onMouseLeave={() => onHover?.(null)}
    >
      <a
        href={item.url}
        target="_blank"
        rel="noreferrer noopener"
        className={`web-cite-sup${highlighted ? " is-highlighted" : ""}`}
        aria-label={`引用 [${item.index}]：${item.title}（在新标签打开原文）`}
        onFocus={() => onHover?.(item.index)}
        onBlur={() => onHover?.(null)}
      >
        {item.index}
      </a>
      <CitationPreviewCard item={item} onOpenSnapshot={onOpenSnapshot} />
    </span>
  );
}

/**
 * Compact footer icon-pill strip (`[📖 1 ↗] [</> 2 ↗] [🌐 3 ↗]`) aligned 1-to-1 with inline superscripts.
 * Hovering reveals a clickable preview card; moving into the card keeps it open for direct click-through.
 */
export function WebCitationDock({
  items,
  activeIndex,
  onHover,
  onOpenSnapshot,
}: {
  items: WebCitationItem[];
  activeIndex: number | null;
  onHover?: (index: number | null) => void;
  onOpenSnapshot?: (item: WebCitationItem) => void;
}) {
  if (!items.length) return null;

  return (
    <div className="web-cite-dock" aria-label="参考文献与来源索引">
      {items.map((item) => {
        const isHighlighted = activeIndex === item.index;
        return (
          <span
            className="web-cite-anchor"
            key={item.key}
            onMouseEnter={() => onHover?.(item.index)}
            onMouseLeave={() => onHover?.(null)}
          >
            <a
              href={item.url}
              target="_blank"
              rel="noreferrer noopener"
              className={`web-cite-pill${isHighlighted ? " is-highlighted" : ""}`}
              aria-label={`[${item.index}] ${item.title}（打开原文）`}
              onFocus={() => onHover?.(item.index)}
              onBlur={() => onHover?.(null)}
            >
              <span className="web-cite-pill-kind">
                <CitationKindIcon kind={item.kind} size={11} />
              </span>
              <span className="web-cite-pill-num">{item.index}</span>
              <ArrowUpRight size={10} className="web-cite-pill-ext" aria-hidden="true" />
            </a>
            <CitationPreviewCard item={item} onOpenSnapshot={onOpenSnapshot} />
          </span>
        );
      })}
    </div>
  );
}
