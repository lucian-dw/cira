import { useEffect, useId, useMemo, useState } from "react";
import {
  ChevronDown,
  ExternalLink,
  KeyRound,
  Search,
  Terminal,
} from "lucide-react";
import { DisclosurePanel } from "../../components/ui/Disclosure";
import { api } from "../../lib/api";
import {
  DOMAIN_SHORT_LABELS,
  type PublicDatasetCatalogData,
  type PublicDatasetEntry,
  type PublicDatasetHighlight,
} from "./types";

let cachedCatalog: PublicDatasetCatalogData | null = null;

function matchesQuery(entry: PublicDatasetEntry, needle: string): boolean {
  if (!needle) return true;
  const haystacks = [
    entry.name,
    entry.full_name,
    entry.domain,
    DOMAIN_SHORT_LABELS[entry.domain] ?? "",
    entry.data_role_label,
    entry.summary,
    entry.scale,
    entry.format,
    entry.mount_guide,
    ...(entry.highlights ?? []).flatMap((h) => [h.label, h.emphasis, h.detail ?? ""]),
    ...entry.taxonomy.flatMap((group) => [group.label, ...group.values]),
  ];
  return haystacks.some((part) => part.toLocaleLowerCase().includes(needle));
}

function cardHighlights(entry: PublicDatasetEntry): PublicDatasetHighlight[] {
  if (entry.highlights && entry.highlights.length > 0) return entry.highlights;
  const fallback: PublicDatasetHighlight[] = [
    { label: "规模", emphasis: entry.scale },
    { label: "格式", emphasis: entry.format },
  ];
  if (entry.taxonomy.length > 0) {
    fallback.push({
      label: "分类",
      emphasis: entry.taxonomy[0].values.join(" · "),
    });
  }
  return fallback;
}

function PublicDatasetCard({ entry }: { entry: PublicDatasetEntry }) {
  const [expanded, setExpanded] = useState(false);
  const drawerId = useId();
  const highlights = cardHighlights(entry);
  const primaryLink = entry.links[0];
  const secondaryLinks = entry.links.slice(1);
  const showAccessBadge = entry.access_mode !== "open_download";

  return (
    <article className="public-dataset-card">
      <header className="public-dataset-head">
        <div className="public-dataset-title-row">
          <div className="public-dataset-title-main">
            <h3>{entry.name}</h3>
            <span className="ds-badge ds-badge-domain is-xs">
              {DOMAIN_SHORT_LABELS[entry.domain] ?? entry.domain.toUpperCase()}
            </span>
          </div>
          {showAccessBadge && (
            <span
              className={
                "ds-badge is-xs " +
                (entry.access_mode === "request_access"
                  ? "ds-badge-warning"
                  : "ds-badge-accent")
              }
            >
              {entry.access_mode === "request_access" ? (
                <KeyRound size={11} aria-hidden="true" />
              ) : (
                <Terminal size={11} aria-hidden="true" />
              )}
              {entry.access_label}
            </span>
          )}
        </div>
        <p className="public-dataset-role">{entry.data_role_label}</p>
      </header>

      <p className="public-dataset-summary">{entry.summary}</p>

      <dl className="public-dataset-highlights">
        {highlights.map((item, idx) => (
          <div key={`${item.label}-${idx}`}>
            <dt>{item.label}</dt>
            <dd>
              <strong>{item.emphasis}</strong>
              {item.detail && <span className="public-highlight-detail">{item.detail}</span>}
            </dd>
          </div>
        ))}
      </dl>

      <footer className="public-dataset-footer">
        {primaryLink ? (
          <a
            href={primaryLink.url}
            target="_blank"
            rel="noopener noreferrer"
            className="public-dataset-link"
          >
            <span>{primaryLink.label}</span>
            <ExternalLink size={12} aria-hidden="true" />
          </a>
        ) : (
          <span />
        )}
        <button
          type="button"
          className={"public-expand-btn" + (expanded ? " is-open" : "")}
          aria-expanded={expanded}
          aria-controls={drawerId}
          onClick={() => setExpanded((open) => !open)}
        >
          <span>接入与许可</span>
          <ChevronDown size={13} aria-hidden="true" />
        </button>
      </footer>

      <DisclosurePanel id={drawerId} open={expanded} className="public-dataset-drawer">
        <div className="public-dataset-drawer-body">
          <div className="public-drawer-block">
            <h4>接入本工作台</h4>
            <p>{entry.mount_guide}</p>
          </div>

          {entry.taxonomy.map((group, idx) => (
            <div key={`${group.label}-${idx}`} className="public-drawer-block">
              <h4>{group.label}</h4>
              <p>{group.values.join(" · ")}</p>
            </div>
          ))}

          <div className="public-drawer-meta">
            <p>{entry.full_name}</p>
            <p>{entry.license}</p>
          </div>

          {secondaryLinks.length > 0 && (
            <div className="public-drawer-links">
              {secondaryLinks.map((link) => (
                <a
                  key={link.url}
                  href={link.url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="public-drawer-link"
                >
                  <span>{link.label}</span>
                  <ExternalLink size={11} aria-hidden="true" />
                </a>
              ))}
            </div>
          )}
        </div>
      </DisclosurePanel>
    </article>
  );
}

export default function PublicDatasetCatalog() {
  const [catalog, setCatalog] = useState<PublicDatasetCatalogData | null>(cachedCatalog);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [domain, setDomain] = useState<string>("all");
  const [query, setQuery] = useState("");

  useEffect(() => {
    if (cachedCatalog && attempt === 0) {
      setCatalog(cachedCatalog);
      return;
    }
    const controller = new AbortController();
    setError("");
    void api<PublicDatasetCatalogData>(
      "/catalog/public-datasets",
      "GET",
      undefined,
      controller.signal,
    ).then(
      (result) => {
        if (!controller.signal.aborted) {
          cachedCatalog = result;
          setCatalog(result);
        }
      },
      (reason: unknown) => {
        if (!controller.signal.aborted) {
          setError(reason instanceof Error ? reason.message : String(reason));
        }
      },
    );
    return () => controller.abort();
  }, [attempt]);

  const counts = useMemo(() => {
    const map: Record<string, number> = { all: 0 };
    for (const item of catalog?.datasets ?? []) {
      map.all += 1;
      map[item.domain] = (map[item.domain] ?? 0) + 1;
    }
    return map;
  }, [catalog]);

  const filtered = useMemo(() => {
    const needle = query.trim().toLocaleLowerCase();
    return (catalog?.datasets ?? []).filter(
      (entry) =>
        (domain === "all" || entry.domain === domain) &&
        matchesQuery(entry, needle),
    );
  }, [catalog, domain, query]);

  if (error) {
    return (
      <div className="dataset-board-empty" role="alert">
        <p>无法加载公开数据集参考目录：{error}</p>
        <button type="button" onClick={() => setAttempt((n) => n + 1)}>
          重试
        </button>
      </div>
    );
  }

  if (!catalog) {
    return (
      <p className="dataset-board-empty" role="status">
        正在加载公开数据集参考目录…
      </p>
    );
  }

  return (
    <div className="public-catalog">
      <div className="public-catalog-controls">
        <div className="public-domain-pills" role="group" aria-label="按算法库筛选">
          <button
            type="button"
            className={"board-filter-pill" + (domain === "all" ? " is-active" : "")}
            aria-pressed={domain === "all"}
            onClick={() => setDomain("all")}
          >
            全部 <span>{counts.all ?? 0}</span>
          </button>
          {catalog.domains.map((item) => (
            <button
              key={item.id}
              type="button"
              className={"board-filter-pill" + (domain === item.id ? " is-active" : "")}
              aria-pressed={domain === item.id}
              onClick={() => setDomain(item.id)}
            >
              {DOMAIN_SHORT_LABELS[item.id] ?? item.label}{" "}
              <span>{counts[item.id] ?? 0}</span>
            </button>
          ))}
        </div>

        <label className="dataset-board-search">
          <Search size={14} aria-hidden="true" />
          <input
            type="search"
            aria-label="搜索公开数据集"
            placeholder="搜索名称、格式、分类…"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
          />
        </label>
      </div>

      {filtered.length === 0 ? (
        <p className="dataset-board-empty">
          没有匹配的公开数据集，可以尝试切换方向或清空筛选词。
        </p>
      ) : (
        <div className="public-catalog-grid">
          {filtered.map((entry) => (
            <PublicDatasetCard key={entry.id} entry={entry} />
          ))}
        </div>
      )}
    </div>
  );
}
