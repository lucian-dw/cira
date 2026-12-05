/**
 * Pure, framework-free helpers for paper-style numbered inline citations (`[1](URL)`),
 * arXiv/GitHub URL normalization, source metadata hydration from tool receipts,
 * and remark AST annotation.
 */

export type WebCitationKind = "paper" | "code" | "web";

export type WebSourceMeta = {
  url: string;
  title: string;
  kind: WebCitationKind;
  host: string;
  meta: string;
  locator?: string;
  artifactId?: string;
  offset?: number;
  nextOffset?: number;
};

export type WebCitationItem = WebSourceMeta & {
  index: number;
  key: string;
};

export type WebCitationBundle = {
  items: WebCitationItem[];
  byIndex: Record<number, WebCitationItem>;
  keyToIndex: Record<string, number>;
};

export type WebTraceStepLike = {
  tool: string;
  arguments?: Record<string, any> | null;
  result?: Record<string, any> | null;
};

const ARXIV_URL_RE =
  /arxiv\.org\/(?:abs|html|pdf)\/([0-9]{4}\.[0-9]{4,5})(v\d+)?/i;
const GITHUB_BLOB_RE =
  /^https?:\/\/(?:www\.)?github\.com\/([^/]+)\/([^/]+)\/blob\/[^/]+\/(.+)$/i;
const GITHUB_RAW_RE =
  /^https?:\/\/raw\.githubusercontent\.com\/([^/]+)\/([^/]+)\/([^/]+)\/(.+)$/i;

/** Convert raw.githubusercontent.com links to GitHub's readable syntax-highlighted blob viewer. */
export function humanReadableSourceUrl(rawUrl: string): string {
  const m = rawUrl.match(GITHUB_RAW_RE);
  if (m) return `https://github.com/${m[1]}/${m[2]}/blob/${m[3]}/${m[4]}`;
  return rawUrl;
}
const GITHUB_REPO_RE =
  /^https?:\/\/(?:www\.)?github\.com\/([^/]+)\/([^/?#]+)\/?$/i;

const PAPER_HOSTS = new Set([
  "arxiv.org",
  "ar5iv.labs.arxiv.org",
  "openreview.net",
  "doi.org",
  "dx.doi.org",
  "aclanthology.org",
  "proceedings.mlr.press",
  "proceedings.neurips.cc",
  "papers.nips.cc",
  "ieeexplore.ieee.org",
  "dl.acm.org",
  "nature.com",
  "science.org",
  "pubmed.ncbi.nlm.nih.gov",
  "semanticscholar.org",
  "hal.science",
]);

const CODE_HOSTS = new Set([
  "github.com",
  "raw.githubusercontent.com",
  "gist.github.com",
  "gitlab.com",
  "huggingface.co",
  "pypi.org",
]);

function extractFragment(rawUrl: string): string {
  const hashIdx = (rawUrl || "").indexOf("#");
  if (hashIdx < 0) return "";
  return rawUrl.slice(hashIdx + 1).trim();
}

/** Document-level key (strips version & fragment) used only for hydrating shared paper titles. */
export function webDocumentKey(rawUrl: string): string {
  const trimmed = (rawUrl || "").trim();
  if (!trimmed) return "";

  const arxiv = trimmed.match(ARXIV_URL_RE);
  if (arxiv) {
    return `arxiv:${arxiv[1].toLowerCase()}`;
  }

  const ghBlob = trimmed.match(GITHUB_BLOB_RE);
  if (ghBlob) {
    return `gh:${ghBlob[1].toLowerCase()}/${ghBlob[2].toLowerCase()}/${ghBlob[3].split(/[?#]/)[0]}`;
  }
  const ghRaw = trimmed.match(GITHUB_RAW_RE);
  if (ghRaw) {
    return `gh:${ghRaw[1].toLowerCase()}/${ghRaw[2].toLowerCase()}/${ghRaw[4].split(/[?#]/)[0]}`;
  }

  try {
    const parsed = new URL(trimmed);
    const host = parsed.hostname.replace(/^www\./i, "").toLowerCase();
    const path = parsed.pathname.replace(/\/+$/, "") || "/";
    return `${host}${path}${parsed.search}`;
  } catch {
    return trimmed.split("#")[0].toLowerCase();
  }
}

/** Citation-level deduplication key that preserves arXiv versions (v1 vs v4) and URL #fragments (#footnote5, #alg1, #L28-L33). */
export function webSourceKey(rawUrl: string): string {
  const trimmed = (rawUrl || "").trim();
  if (!trimmed) return "";
  const frag = extractFragment(trimmed).toLowerCase();
  const fragSuffix = frag ? `#${frag}` : "";

  const arxiv = trimmed.match(ARXIV_URL_RE);
  if (arxiv) {
    const ver = (arxiv[2] ?? "").toLowerCase();
    return `arxiv:${arxiv[1].toLowerCase()}${ver}${fragSuffix}`;
  }

  const ghBlob = trimmed.match(GITHUB_BLOB_RE);
  if (ghBlob) {
    return `gh:${ghBlob[1].toLowerCase()}/${ghBlob[2].toLowerCase()}/${ghBlob[3].split(/[?#]/)[0]}${fragSuffix}`;
  }
  const ghRaw = trimmed.match(GITHUB_RAW_RE);
  if (ghRaw) {
    return `gh:${ghRaw[1].toLowerCase()}/${ghRaw[2].toLowerCase()}/${ghRaw[4].split(/[?#]/)[0]}${fragSuffix}`;
  }

  try {
    const parsed = new URL(trimmed);
    const host = parsed.hostname.replace(/^www\./i, "").toLowerCase();
    const path = parsed.pathname.replace(/\/+$/, "") || "/";
    return `${host}${path}${parsed.search}${fragSuffix}`;
  } catch {
    return trimmed.toLowerCase();
  }
}

export function classifyWebSource(
  rawUrl: string,
  sourceKind?: string | null,
): { kind: WebCitationKind; host: string; fallbackTitle: string; shortMeta: string } {
  const trimmed = (rawUrl || "").trim();
  const arxiv = trimmed.match(ARXIV_URL_RE);
  if (arxiv) {
    const id = `${arxiv[1]}${arxiv[2] ?? ""}`;
    return {
      kind: "paper",
      host: "arxiv.org",
      fallbackTitle: `arXiv:${id}`,
      shortMeta: `arXiv:${id}`,
    };
  }

  const ghBlob = trimmed.match(GITHUB_BLOB_RE);
  const ghRawMatch = ghBlob ? null : trimmed.match(GITHUB_RAW_RE);
  if (ghBlob || ghRawMatch) {
    const owner = ghBlob ? ghBlob[1] : ghRawMatch![1];
    const repo = ghBlob ? ghBlob[2] : ghRawMatch![2];
    const rawPath = ghBlob ? ghBlob[3] : ghRawMatch![4];
    const path = rawPath.split(/[?#]/)[0];
    const file = path.split("/").pop() || path;
    return {
      kind: "code",
      host: "github.com",
      fallbackTitle: `${owner}/${repo} · ${file}`,
      shortMeta: `${owner}/${repo}`,
    };
  }

  const ghRepo = trimmed.match(GITHUB_REPO_RE);
  if (ghRepo) {
    return {
      kind: "code",
      host: "github.com",
      fallbackTitle: `${ghRepo[1]}/${ghRepo[2]}`,
      shortMeta: "GitHub",
    };
  }

  let host = "";
  let tail = "";
  try {
    const parsed = new URL(trimmed);
    host = parsed.hostname.replace(/^www\./i, "").toLowerCase();
    const parts = parsed.pathname.split("/").filter(Boolean);
    tail = parts.length ? parts[parts.length - 1] : "";
  } catch {
    return { kind: "web", host: "", fallbackTitle: trimmed || "外部来源", shortMeta: "Web" };
  }

  const normalizedKind = (sourceKind ?? "").toLowerCase();
  const kind: WebCitationKind =
    normalizedKind === "code" || CODE_HOSTS.has(host)
      ? "code"
      : normalizedKind === "arxiv_html" ||
          normalizedKind === "pdf" ||
          PAPER_HOSTS.has(host) ||
          /\.pdf$/i.test(tail)
        ? "paper"
        : "web";

  const fallbackTitle = tail && tail.length <= 48 ? `${host} · ${tail}` : host || trimmed;
  return { kind, host, fallbackTitle, shortMeta: host || "Web" };
}

function cleanSourceTitle(rawTitle: unknown, fallback: string): string {
  if (typeof rawTitle !== "string") return fallback;
  const cleaned = rawTitle.replace(/\s+/g, " ").trim();
  if (!cleaned || /^https?:\/\//i.test(cleaned)) return fallback;
  return cleaned;
}

/**
 * Hydrate a URL-keyed metadata catalog from a turn's `web_search` and `web_fetch` receipts
 * so inline citations and footer icon cards display real paper titles & dates.
 */
export function buildWebSourceCatalog(
  steps: WebTraceStepLike[],
): Map<string, WebSourceMeta> {
  const catalog = new Map<string, WebSourceMeta>();

  const upsertKey = (key: string, url: string, next: Partial<WebSourceMeta>, preferOverExisting: boolean) => {
    if (!key) return;
    const prev = catalog.get(key);
    const classified = classifyWebSource(url, next.kind);
    if (!prev) {
      catalog.set(key, {
        url: next.url || url,
        title: cleanSourceTitle(next.title, classified.fallbackTitle),
        kind: next.kind ?? classified.kind,
        host: next.host || classified.host,
        meta: next.meta || classified.shortMeta,
        locator: next.locator,
        artifactId: next.artifactId,
        offset: next.offset,
        nextOffset: next.nextOffset,
      });
      return;
    }
    if (preferOverExisting) {
      const betterTitle =
        next.title && !/^https?:\/\//i.test(next.title) && next.title !== classified.fallbackTitle
          ? next.title
          : prev.title;
      catalog.set(key, {
        url: prev.url || next.url || url,
        title: cleanSourceTitle(betterTitle, prev.title),
        kind: next.kind ?? prev.kind,
        host: next.host || prev.host,
        meta: next.meta && next.meta.length >= prev.meta.length ? next.meta : prev.meta,
        locator: next.locator ?? prev.locator,
        artifactId: next.artifactId ?? prev.artifactId,
        offset: next.offset ?? prev.offset,
        nextOffset: next.nextOffset ?? prev.nextOffset,
      });
    }
  };

  const upsert = (url: string, next: Partial<WebSourceMeta>, preferOverExisting: boolean) => {
    const exactKey = webSourceKey(url);
    const docKey = webDocumentKey(url);
    upsertKey(exactKey, url, next, preferOverExisting);
    if (docKey && docKey !== exactKey) {
      // Document-level entry supplies shared paper titles without overwriting anchor-specific offsets.
      upsertKey(
        docKey,
        url.split("#")[0],
        {
          url: (next.url || url).split("#")[0],
          title: next.title,
          kind: next.kind,
          host: next.host,
          meta: classifyWebSource(url, next.kind).shortMeta,
        },
        false,
      );
    }
  };

  for (const step of steps) {
    const val = step.result?.value;
    if (!val || typeof val !== "object") continue;

    if (step.tool === "web_search" && Array.isArray(val.results)) {
      for (const item of val.results) {
        if (!item || typeof item !== "object" || typeof item.url !== "string") continue;
        const classified = classifyWebSource(item.url, item.source);
        const parts: string[] = [];
        if (typeof item.arxiv_id === "string" && item.arxiv_id) {
          parts.push(`arXiv:${item.arxiv_id}`);
        } else if (classified.shortMeta) {
          parts.push(classified.shortMeta);
        }
        if (typeof item.date === "string" && item.date.trim()) {
          parts.push(item.date.trim().slice(0, 7));
        }
        upsert(
          item.url,
          {
            url: item.url,
            title: cleanSourceTitle(item.title, classified.fallbackTitle),
            kind: classified.kind,
            host: classified.host,
            meta: parts.join(" · "),
          },
          false,
        );
      }
    } else if (
      step.tool === "web_fetch" ||
      (step.tool === "read_context_artifact" && val.untrusted_external_web === true)
    ) {
      const url =
        (typeof val.url === "string" && val.url) ||
        (typeof val.canonical_url === "string" && val.canonical_url) ||
        (typeof step.arguments?.url === "string" ? step.arguments.url : "");
      if (!url) continue;
      const canonical =
        typeof val.canonical_url === "string" && val.canonical_url ? val.canonical_url : url;
      const classified = classifyWebSource(canonical, val.source_kind);
      const rawLocator =
        typeof val.locator === "string" ? val.locator.replace(/^match:/i, "").trim() : undefined;
      const metaParts = [classified.shortMeta];
      if (rawLocator && rawLocator.length <= 28) metaParts.push(rawLocator);
      const artifactId =
        typeof val.artifact_id === "string" && val.artifact_id
          ? val.artifact_id
          : typeof val.reference?.id === "string"
            ? val.reference.id
            : typeof step.arguments?.artifact_id === "string"
              ? step.arguments.artifact_id
              : undefined;
      const offset = typeof val.offset === "number" ? val.offset : undefined;
      const nextOffset = typeof val.next_offset === "number" ? val.next_offset : undefined;
      const entryMeta: Partial<WebSourceMeta> = {
        url: humanReadableSourceUrl(canonical),
        title: cleanSourceTitle(val.title, classified.fallbackTitle),
        kind: classified.kind,
        host: classified.host,
        meta: metaParts.filter(Boolean).join(" · "),
        locator: rawLocator,
        artifactId,
        offset,
        nextOffset,
      };
      upsert(canonical, entryMeta, true);
      if (rawLocator && rawLocator.startsWith("#") && !canonical.includes("#")) {
        upsert(`${canonical}${rawLocator}`, { ...entryMeta, url: `${humanReadableSourceUrl(canonical)}${rawLocator}` }, true);
      }
    }
  }

  return catalog;
}

/** Strip fenced code, inline code, and math spans before scanning prose for `[1](https://...)`. */
function maskNonProseSpans(text: string): string {
  return text
    .replace(/^ {0,3}(`{3,}|~{3,})[^\n]*\n[\s\S]*?^ {0,3}\1[ \t]*$/gm, "")
    .replace(/`[^`\n]+`/g, "")
    .replace(/\$\$[\s\S]*?\$\$/g, "");
}

const INLINE_CITE_RE = /\[(?:\[)?(\d{1,2})(?:\])?\]\((https?:\/\/[^\s)]+)\)/g;

/**
 * Extract ordered, deduplicated numbered inline citations `[1](URL)` from answer prose
 * and hydrate them with real source titles from `catalog`.
 */
export function extractInlineWebCitations(
  markdownText: string,
  catalog?: Map<string, WebSourceMeta>,
): WebCitationBundle {
  const items: WebCitationItem[] = [];
  const byIndex: Record<number, WebCitationItem> = {};
  const keyToIndex: Record<string, number> = {};

  if (!markdownText) return { items, byIndex, keyToIndex };
  const prose = maskNonProseSpans(markdownText);
  INLINE_CITE_RE.lastIndex = 0;

  let match: RegExpExecArray | null;
  while ((match = INLINE_CITE_RE.exec(prose)) !== null) {
    const rawUrl = match[2].replace(/[.,;]+$/, "");
    const key = webSourceKey(rawUrl);
    if (!key || keyToIndex[key] != null) continue;

    const nextIndex = items.length + 1;
    const exactHydrated = catalog?.get(key);
    const docHydrated = exactHydrated ?? catalog?.get(webDocumentKey(rawUrl));
    const classified = classifyWebSource(rawUrl);
    const frag = extractFragment(rawUrl);
    const baseMeta = exactHydrated?.meta ?? classified.shortMeta;
    const metaWithFrag =
      frag && !baseMeta.toLowerCase().includes(frag.toLowerCase())
        ? `${baseMeta} · #${frag}`
        : baseMeta;
    const entry: WebCitationItem = {
      index: nextIndex,
      key,
      url: humanReadableSourceUrl(rawUrl),
      title: exactHydrated?.title ?? docHydrated?.title ?? classified.fallbackTitle,
      kind: exactHydrated?.kind ?? docHydrated?.kind ?? classified.kind,
      host: exactHydrated?.host ?? docHydrated?.host ?? classified.host,
      meta: metaWithFrag,
      locator: exactHydrated?.locator ?? (frag ? `#${frag}` : undefined),
      artifactId: exactHydrated?.artifactId,
      offset: exactHydrated?.offset,
      nextOffset: exactHydrated?.nextOffset,
    };
    items.push(entry);
    byIndex[nextIndex] = entry;
    keyToIndex[key] = nextIndex;
  }

  return { items, byIndex, keyToIndex };
}

type MdastNode = {
  type: string;
  value?: string;
  url?: string;
  data?: Record<string, any>;
  children?: MdastNode[];
};

const PURE_CITE_LABEL_RE = /^\[?\d{1,2}\]?$/;
const PROTECTED_NODE_TYPES = new Set([
  "code",
  "inlineCode",
  "math",
  "inlineMath",
  "definition",
  "image",
  "imageReference",
  "html",
]);

/**
 * Remark plugin that tags inline `[1](https://...)` links with `data-web-citation`
 * so `Markdown.tsx` renders them as superscript badges linked to the footer reference dock.
 */
export function remarkWebCitations({
  citations,
}: {
  citations?: WebCitationBundle;
} = {}) {
  return function transform(tree: MdastNode) {
    if (!citations || citations.items.length === 0) return;

    function visit(node: MdastNode) {
      if (PROTECTED_NODE_TYPES.has(node.type)) return;
      if (
        node.type === "link" &&
        typeof node.url === "string" &&
        /^https?:\/\//i.test(node.url) &&
        Array.isArray(node.children) &&
        node.children.length === 1 &&
        node.children[0].type === "text" &&
        PURE_CITE_LABEL_RE.test((node.children[0].value ?? "").trim())
      ) {
        const key = webSourceKey(node.url);
        const mappedIndex = citations!.keyToIndex[key];
        if (mappedIndex != null) {
          node.children[0].value = String(mappedIndex);
          node.data = {
            ...(node.data ?? {}),
            hProperties: {
              ...((node.data?.hProperties as Record<string, any>) ?? {}),
              "data-web-citation": String(mappedIndex),
            },
          };
          return;
        }
      }
      if (Array.isArray(node.children)) {
        for (const child of node.children) {
          visit(child);
        }
      }
    }

    visit(tree);
  };
}
