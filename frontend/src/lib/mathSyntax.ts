/** Math compatibility inside the Markdown grammar. Source text is never rewritten. */
type Token = { type: string; start: { offset?: number }; end: { offset?: number } };
type Node = { type: string; value?: string; children?: Node[]; data?: Record<string, any>; position?: { start: { offset?: number }; end: { offset?: number } } };
type State = (code: number | null) => State | undefined;
type Effects = { enter(name: string): void; exit(name: string): void; consume(code: number): void };

/** Inline legacy delimiters stay within a text line; standalone multiline display uses the AST below. */
function tokenizeLegacyMath(this: unknown, effects: Effects, ok: State, nok: State): State {
  let close = 0;
  let consumed = 0;
  return start;
  function start(code: number | null): State | undefined {
    if (code !== 92) return nok(code);
    effects.enter("inverseLegacyMath");
    effects.consume(code);
    return opener;
  }
  function opener(code: number | null): State | undefined {
    if (code !== 40 && code !== 91) return nok(code);
    close = code === 40 ? 41 : 93;
    effects.consume(code);
    return body;
  }
  function body(code: number | null): State | undefined {
    if (code === null || code === -5 || code === -4 || code === -3 || ++consumed > 32768) return nok(code);
    if (code === 92) { effects.consume(code); return afterSlash; }
    effects.consume(code);
    return body;
  }
  function afterSlash(code: number | null): State | undefined {
    if (code === null || code === -5 || code === -4 || code === -3) return nok(code);
    if (code === close) {
      effects.consume(code); effects.exit("inverseLegacyMath"); return ok;
    }
    // A doubled backslash belongs to the TeX source, as in a matrix row break.
    effects.consume(code);
    return body;
  }
}

export function remarkLegacyMath(this: { data(): Record<string, any> }) {
  const data = this.data();
  (data.micromarkExtensions ??= []).push({ text: { 92: { name: "inverseLegacyMath", tokenize: tokenizeLegacyMath } } });
  (data.fromMarkdownExtensions ??= []).push({
    enter: {
      inverseLegacyMath(this: any, token: Token) {
        this.enter({ type: "inlineMath", value: "" }, token);
      },
    },
    exit: {
      inverseLegacyMath(this: any, token: Token) {
        const source: string = this.sliceSerialize(token);
        const node = this.stack[this.stack.length - 1];
        node.value = source.slice(2, -2);
        node.data = {
          hName: "code",
          hProperties: { className: ["language-math", source.startsWith("\\[") ? "math-display" : "math-inline"], "data-math-source": source },
          hChildren: [{ type: "text", value: node.value }],
        };
        this.exit(token);
      },
    },
  });
}

/** Mark only an unclosed, trailing math fence as pending while a response streams. */
export function remarkMathState({ streaming = false }: { streaming?: boolean } = {}) {
  return (tree: Node, file: { value?: unknown }) => {
    const source = String(file.value ?? "");
    const visit = (node: Node) => {
      if (node.type === "paragraph") {
        const start = node.position?.start.offset;
        const end = node.position?.end.offset;
        if (typeof start === "number" && typeof end === "number") {
          const raw = source.slice(start, end);
          // Whole-block matching respects the Markdown container selected by the
          // parser. TeX's internal nested braces and line breaks stay intact.
          const match = /^\\\[[ \t]*\r?\n([\s\S]*?)\r?\n[ \t>]*\\\][ \t]*$/.exec(raw);
          if (match) {
            const closingPrefix = /\r?\n([ \t>]*)(?=\\\][ \t]*$)/.exec(raw)?.[1] ?? "";
            const value = match[1].split(/\r?\n/).map((line) =>
              closingPrefix && line.startsWith(closingPrefix) ? line.slice(closingPrefix.length) : line
            ).join("\n");
            node.type = "math";
            node.value = value;
            delete node.children;
            node.data = {
              hName: "pre",
              hChildren: [{ type: "element", tagName: "code",
                properties: { className: ["language-math", "math-display"] },
                children: [{ type: "text", value }] }],
            };
          }
        }
      }
      if (node.type === "math" || node.type === "inlineMath") {
        const start = node.position?.start.offset;
        const end = node.position?.end.offset;
        const raw = typeof start === "number" && typeof end === "number" ? source.slice(start, end) : "";
        const properties = node.data?.hProperties ?? {};
        let pending = false;
        if (streaming && node.type === "math" && raw && !raw.startsWith("\\[") && !source.slice(end).trim()) {
          const lines = raw.split(/\r?\n/);
          const opening = lines[0].match(/\${2,}/)?.[0].length ?? 2;
          const closing = lines.slice(1).some((line) => {
            const marker = line.replace(/^(?:\s*>\s*)+/, "").trim();
            return /^\${2,}$/.test(marker) && marker.length >= opening;
          });
          pending = !closing;
        }
        // A complete single-line $$...$$ is a display expression, still in its original paragraph.
        const display = node.type === "math" || /math-display/.test(String(properties.className)) || /^\$\$/.test(raw);
        node.data = { ...node.data, hProperties: { ...properties,
          className: ["language-math", display ? "math-display" : "math-inline"],
          "data-math-state": pending ? "pending" : "complete",
          "data-math-source": raw || properties["data-math-source"] || node.value || "",
        }};
        // remark-math represents a block as pre > code; carry the state to code too.
        if (node.type === "math") {
          for (const child of node.data?.hChildren ?? []) {
            if (child.type === "element" && child.tagName === "code") {
              child.properties = { ...child.properties,
                "data-math-state": pending ? "pending" : "complete",
                "data-math-source": raw || node.value || "",
              };
            }
          }
        }
      }
      node.children?.forEach(visit);
    };
    visit(tree);
  };
}

/** Deprecated compatibility export: Markdown source is passed through unchanged. */
export function normalizeMath(text: string): string { return text; }
