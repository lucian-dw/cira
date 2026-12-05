import {
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
} from "react";
import { createPortal } from "react-dom";
import { AlertCircle, Check, ChevronDown, Search, X } from "lucide-react";
import type { Json } from "../../lib/api";
import {
  CANONICAL_FAMILY_ORDER,
  VARIANT_PRIORITY,
  formatVariantLabel,
  variantGroupLabel,
  workflowAlgorithm,
} from "../../lib/algorithmNames";
import {
  workflowMethodBlocker,
  workflowMethodSupported,
} from "../../lib/workflowSelection";
import "../../styles/algorithm-picker.css";

export type AlgorithmPickerProps = {
  libraryId: string;
  catalog: Json[];
  algorithmId: string;
  variant?: string | null;
  disabled?: boolean;
  ariaLabel?: string;
  showVariantSwitcher?: boolean;
  onSelect: (row: Json) => void;
};

type VariantOption = {
  variant: string;
  label: string;
  row: Json;
  supported: boolean;
  blocker: string;
};

type GroupedAlgorithm = {
  algorithmId: string;
  shortName: string;
  subtitleZh: string;
  formalNameEn: string;
  family: string;
  rows: Json[];
  variants: VariantOption[];
  selectable: boolean;
  blocker: string;
  searchText: string;
};

type FamilyBucket = {
  name: string;
  items: GroupedAlgorithm[];
};

const RAW_FAMILY_LABELS: Record<string, string> = {
  analytical: "解析重建",
  analytical_3d: "解析重建",
  iterative: "代数与最小二乘",
  statistical: "统计重建",
  variational: "正则化与优化",
  constrained_variational: "约束全变分",
  deep: "深度学习与扩散模型",
  straight_ray: "直线射线走时层析",
  eikonal: "弯曲射线走时层析",
  ray_born: "Born 散射反演",
  full_wave: "全波形反演",
};

function sortRowsByVariant(libraryId: string, rows: Json[]): Json[] {
  const priority = VARIANT_PRIORITY[libraryId] ?? [];
  return [...rows].sort((a, b) => {
    const va = String(a.variant ?? "").trim();
    const vb = String(b.variant ?? "").trim();
    const ia = priority.indexOf(va);
    const ib = priority.indexOf(vb);
    const ra = ia === -1 ? priority.length : ia;
    const rb = ib === -1 ? priority.length : ib;
    if (ra !== rb) return ra - rb;
    return va.localeCompare(vb);
  });
}

function normalizeFamily(
  libraryId: string,
  algorithmId: string,
  resolvedGroup: string,
  rawFamily?: string | null,
): string {
  if (resolvedGroup) return resolvedGroup;
  const trimmed = String(rawFamily ?? "").trim();
  if (!trimmed) return "其他方法";
  const lowered = trimmed.toLowerCase();
  if (RAW_FAMILY_LABELS[lowered]) return RAW_FAMILY_LABELS[lowered];
  if (lowered === algorithmId.trim().toLowerCase()) return "其他方法";
  return trimmed;
}

function sortFamilies(libraryId: string, names: string[]): string[] {
  const order = CANONICAL_FAMILY_ORDER[libraryId] ?? [];
  return [...names].sort((a, b) => {
    if (a === "其他方法" && b !== "其他方法") return 1;
    if (b === "其他方法" && a !== "其他方法") return -1;
    const ai = order.indexOf(a);
    const bi = order.indexOf(b);
    if (ai !== -1 && bi !== -1) return ai - bi;
    if (ai !== -1) return -1;
    if (bi !== -1) return 1;
    return a.localeCompare(b, "zh-CN");
  });
}

function uniqueNonEmpty(values: string[]): string[] {
  const out: string[] = [];
  const seen = new Set<string>();
  for (const val of values) {
    const trimmed = val.trim();
    if (!trimmed || seen.has(trimmed)) continue;
    seen.add(trimmed);
    out.push(trimmed);
  }
  return out;
}

function pickRowForAlgorithm(
  item: GroupedAlgorithm,
  currentVariant?: string | null,
): Json | undefined {
  const supportedRows = item.rows.filter((row) => workflowMethodSupported(row));
  if (!supportedRows.length) return undefined;
  const cleanVariant = (currentVariant ?? "").trim();
  if (cleanVariant) {
    const matching = supportedRows.find(
      (row) => String(row.variant ?? "").trim() === cleanVariant,
    );
    if (matching) return matching;
  }
  return supportedRows[0];
}

export default function AlgorithmPicker({
  libraryId,
  catalog,
  algorithmId,
  variant,
  disabled = false,
  ariaLabel = "重建算法",
  showVariantSwitcher = true,
  onSelect,
}: AlgorithmPickerProps) {
  const uid = useId().replaceAll(":", "");
  const listId = `${uid}-listbox`;
  const variantLabelId = `${uid}-variant-label`;

  const triggerRef = useRef<HTMLButtonElement>(null);
  const popoverRef = useRef<HTMLDivElement>(null);
  const searchRef = useRef<HTMLInputElement>(null);

  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [activeIndex, setActiveIndex] = useState(-1);
  const [placement, setPlacement] = useState<"top" | "bottom">("bottom");
  const [container, setContainer] = useState<Element | null>(null);
  const [position, setPosition] = useState({
    left: 0,
    top: 0,
    width: 340,
    maxHeight: 360,
  });

  const lib = (libraryId ?? "").trim().toLowerCase();

  // Deduplicate catalog rows by algorithm_id for the active modality.
  const groupedItems = useMemo<GroupedAlgorithm[]>(() => {
    const modalRows = catalog.filter(
      (row) =>
        row &&
        row.algorithm_id &&
        (!row.library_id || String(row.library_id).toLowerCase() === lib),
    );
    const byAlg = new Map<string, Json[]>();
    for (const row of modalRows) {
      const id = String(row.algorithm_id);
      const list = byAlg.get(id);
      if (list) list.push(row);
      else byAlg.set(id, [row]);
    }

    const result: GroupedAlgorithm[] = [];
    for (const [id, rawRows] of byAlg) {
      const rows = sortRowsByVariant(lib, rawRows);
      const rep = rows[0];
      const fallbackName = String(
        rep.display_name ?? rep.name ?? "",
      ).trim();
      const info = workflowAlgorithm(lib, id, undefined, fallbackName || undefined);
      const family = normalizeFamily(lib, id, info.group, rep.family);

      const seenVariants = new Set<string>();
      const variants: VariantOption[] = [];
      for (const row of rows) {
        const rawVar = String(row.variant ?? "").trim();
        if (!rawVar || rawVar.toLowerCase() === "default") continue;
        if (seenVariants.has(rawVar)) continue;
        seenVariants.add(rawVar);
        const supported = workflowMethodSupported(row);
        variants.push({
          variant: rawVar,
          label: formatVariantLabel(lib, rawVar),
          row,
          supported,
          blocker: supported ? "" : workflowMethodBlocker(row),
        });
      }

      const selectable = rows.some((row) => workflowMethodSupported(row));
      const blockers = selectable
        ? []
        : uniqueNonEmpty(rows.map((row) => workflowMethodBlocker(row)));

      const searchParts = [
        info.short_name,
        info.subtitle_zh,
        info.formal_name_en,
        id,
        family,
        fallbackName,
        ...variants.map((v) => `${v.variant} ${v.label}`),
      ];

      result.push({
        algorithmId: id,
        shortName: info.short_name,
        subtitleZh: info.subtitle_zh,
        formalNameEn: info.formal_name_en,
        family,
        rows,
        variants,
        selectable,
        blocker: blockers.join("；"),
        searchText: searchParts.join(" ").toLowerCase(),
      });
    }
    return result;
  }, [catalog, lib]);

  const filteredFamilies = useMemo<FamilyBucket[]>(() => {
    const trimmed = query.trim().toLowerCase();
    const matched = trimmed
      ? groupedItems.filter((item) => item.searchText.includes(trimmed))
      : groupedItems;

    const byFamily = new Map<string, GroupedAlgorithm[]>();
    for (const item of matched) {
      const bucket = byFamily.get(item.family);
      if (bucket) bucket.push(item);
      else byFamily.set(item.family, [item]);
    }

    return sortFamilies(lib, [...byFamily.keys()]).map((name) => ({
      name,
      items: byFamily.get(name) ?? [],
    }));
  }, [groupedItems, lib, query]);

  const flatItems = useMemo(
    () => filteredFamilies.flatMap((group) => group.items),
    [filteredFamilies],
  );

  const selectableIndices = useMemo(
    () =>
      flatItems
        .map((item, idx) => (item.selectable ? idx : -1))
        .filter((idx) => idx >= 0),
    [flatItems],
  );

  const currentItem = useMemo(
    () => groupedItems.find((item) => item.algorithmId === algorithmId),
    [groupedItems, algorithmId],
  );

  const currentDisplay = useMemo(() => {
    const rep = currentItem?.rows[0];
    const fallbackName = rep
      ? String(rep.display_name ?? rep.name ?? "").trim()
      : "";
    return workflowAlgorithm(
      lib,
      algorithmId,
      variant,
      fallbackName || undefined,
    );
  }, [currentItem, lib, algorithmId, variant]);

  const variantOptions = currentItem?.variants ?? [];
  const hasMultipleVariants =
    showVariantSwitcher !== false && variantOptions.length > 1;

  const blockedVariantNotes = useMemo(
    () =>
      variantOptions
        .filter((v) => !v.supported && v.blocker)
        .map((v) => `${v.label}：${v.blocker}`),
    [variantOptions],
  );

  const computePlacement = (r: DOMRect): "top" | "bottom" => {
    const margin = 12;
    const below = window.innerHeight - r.bottom - margin - 6;
    const above = r.top - margin - 6;
    return below < 220 && above > below ? "top" : "bottom";
  };

  const positionPopover = () => {
    if (!triggerRef.current) return;
    const r = triggerRef.current.getBoundingClientRect();
    const margin = 12;
    const width = Math.min(
      Math.max(r.width, 320),
      Math.max(240, window.innerWidth - margin * 2),
    );
    const below = window.innerHeight - r.bottom - margin - 6;
    const above = r.top - margin - 6;
    const nextPlacement = computePlacement(r);
    const up = nextPlacement === "top";
    const maxHeight = Math.max(160, Math.min(380, up ? above : below));
    const measured = popoverRef.current?.scrollHeight ?? maxHeight;
    const actualHeight = Math.min(measured, maxHeight);
    setPlacement(nextPlacement);
    setPosition({
      left: Math.max(
        margin,
        Math.min(r.left, Math.max(margin, window.innerWidth - width - margin)),
      ),
      top: up ? Math.max(margin, r.top - actualHeight - 6) : r.bottom + 6,
      width,
      maxHeight,
    });
  };

  const openPopover = (direction = 1) => {
    if (disabled) return;
    if (triggerRef.current) {
      setPlacement(computePlacement(triggerRef.current.getBoundingClientRect()));
    }
    setQuery("");
    const currentIdx = flatItems.findIndex(
      (item) => item.algorithmId === algorithmId && item.selectable,
    );
    const initialIdx =
      currentIdx >= 0
        ? currentIdx
        : direction < 0
          ? (selectableIndices.at(-1) ?? -1)
          : (selectableIndices[0] ?? -1);
    setActiveIndex(initialIdx);
    setContainer(triggerRef.current?.closest("dialog") ?? document.body);
    setOpen(true);
  };

  const closePopover = (restoreFocus = false) => {
    setOpen(false);
    setQuery("");
    if (restoreFocus) {
      triggerRef.current?.focus();
    }
  };

  const selectItem = (item: GroupedAlgorithm | undefined) => {
    if (!item || !item.selectable || disabled) return;
    const targetRow = pickRowForAlgorithm(item, variant);
    if (!targetRow) return;
    // Reopening the current method must preserve its edited parameters.
    if (item.algorithmId !== algorithmId || (variant && targetRow.variant !== variant)) {
      onSelect(targetRow);
    }
    closePopover(true);
  };

  const moveActive = (delta: number) => {
    if (!selectableIndices.length) {
      setActiveIndex(-1);
      return;
    }
    const pos = selectableIndices.indexOf(activeIndex);
    if (pos < 0) {
      setActiveIndex(
        delta > 0 ? selectableIndices[0] : selectableIndices.at(-1)!,
      );
      return;
    }
    const nextPos =
      (pos + delta + selectableIndices.length) % selectableIndices.length;
    setActiveIndex(selectableIndices[nextPos]);
  };

  useLayoutEffect(() => {
    if (open) positionPopover();
  }, [open, flatItems.length, query]);

  useEffect(() => {
    if (disabled) setOpen(false);
  }, [disabled]);

  useEffect(() => {
    if (!open) return;
    const raf = requestAnimationFrame(() => {
      searchRef.current?.focus();
    });
    return () => cancelAnimationFrame(raf);
  }, [open]);

  useEffect(() => {
    if (!open) return;
    if (!selectableIndices.length) {
      setActiveIndex(-1);
      return;
    }
    const activeItem = flatItems[activeIndex];
    if (!activeItem || !activeItem.selectable) {
      const selectedIdx = flatItems.findIndex(
        (item) => item.algorithmId === algorithmId && item.selectable,
      );
      setActiveIndex(selectedIdx >= 0 ? selectedIdx : selectableIndices[0]);
    }
  }, [open, flatItems, selectableIndices, activeIndex, algorithmId]);

  useEffect(() => {
    if (!open) return;
    const handlePointerDown = (event: PointerEvent) => {
      const target = event.target as Node;
      if (
        !triggerRef.current?.contains(target) &&
        !popoverRef.current?.contains(target)
      ) {
        closePopover(false);
      }
    };
    const handleEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        closePopover(true);
      }
    };
    const handleReposition = () => positionPopover();
    document.addEventListener("pointerdown", handlePointerDown, true);
    document.addEventListener("keydown", handleEscape, true);
    window.addEventListener("resize", handleReposition);
    window.addEventListener("scroll", handleReposition, true);
    return () => {
      document.removeEventListener("pointerdown", handlePointerDown, true);
      document.removeEventListener("keydown", handleEscape, true);
      window.removeEventListener("resize", handleReposition);
      window.removeEventListener("scroll", handleReposition, true);
    };
  }, [open]);

  useEffect(() => {
    if (!open || activeIndex < 0) return;
    const el = document.getElementById(`${uid}-opt-${activeIndex}`);
    if (el && typeof el.scrollIntoView === "function") {
      try {
        el.scrollIntoView({ block: "nearest", behavior: "instant" });
      } catch {
        el.scrollIntoView({ block: "nearest" });
      }
    }
  }, [open, activeIndex, uid]);

  const handleNavigationKeyDown = (
    event: ReactKeyboardEvent<HTMLElement>,
    fromSearch = false,
  ) => {
    const key = event.key;
    if (key === "Tab") {
      if (open) closePopover(false);
      return;
    }
    if (key === "Escape") {
      if (open) {
        event.preventDefault();
        event.stopPropagation();
        closePopover(true);
      }
      return;
    }
    if (key === "ArrowDown" || key === "ArrowUp") {
      event.preventDefault();
      if (!open) {
        openPopover(key === "ArrowDown" ? 1 : -1);
      } else {
        moveActive(key === "ArrowDown" ? 1 : -1);
      }
      return;
    }
    if (key === "Home" || key === "End") {
      if (open && !fromSearch && selectableIndices.length) {
        event.preventDefault();
        setActiveIndex(
          key === "Home" ? selectableIndices[0] : selectableIndices.at(-1)!,
        );
      }
      return;
    }
    if (key === "Enter") {
      event.preventDefault();
      if (open) {
        if (activeIndex >= 0) selectItem(flatItems[activeIndex]);
      } else {
        openPopover();
      }
      return;
    }
    if (key === " " && !fromSearch) {
      event.preventDefault();
      if (open) {
        if (activeIndex >= 0) selectItem(flatItems[activeIndex]);
      } else {
        openPopover();
      }
    }
  };

  const activeOptionId =
    open && activeIndex >= 0 ? `${uid}-opt-${activeIndex}` : undefined;

  // Track flat index while rendering grouped options.
  let runningIndex = -1;

  return (
    <div className="algo-picker">
      <button
        ref={triggerRef}
        type="button"
        role="combobox"
        aria-label={ariaLabel}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={open ? listId : undefined}
        aria-activedescendant={activeOptionId}
        disabled={disabled}
        className={`algo-picker-trigger${open ? " is-open" : ""}`}
        onClick={() => (open ? closePopover(false) : openPopover())}
        onKeyDown={(e) => handleNavigationKeyDown(e, false)}
      >
        <span className="algo-picker-trigger-value">
          <span className="algo-picker-trigger-short">
            {currentDisplay.short_name || algorithmId || "选择重建算法"}
          </span>
          {currentDisplay.subtitle_zh && (
            <span className="algo-picker-trigger-sub">
              {currentDisplay.subtitle_zh}
            </span>
          )}
          {!hasMultipleVariants &&
            showVariantSwitcher === false &&
            currentDisplay.variant_label && (
              <span className="algo-picker-trigger-variant">
                {currentDisplay.variant_label}
              </span>
            )}
        </span>
        <ChevronDown
          size={15}
          className="algo-picker-chevron"
          aria-hidden="true"
        />
      </button>

      {hasMultipleVariants && (
        <div className="algo-picker-variants">
          <div className="algo-picker-variants-row">
            <span className="algo-picker-variants-label" id={variantLabelId}>
              {variantGroupLabel(lib)}
            </span>
            <div
              className="algo-picker-variant-group"
              role="group"
              aria-labelledby={variantLabelId}
            >
              {variantOptions.map((item) => {
                const isSelected = item.variant === (variant ?? "");
                return (
                  <button
                    key={item.variant}
                    type="button"
                    className={`algo-picker-variant-btn${isSelected ? " is-selected" : ""}${!item.supported ? " is-blocked" : ""}`}
                    aria-pressed={isSelected}
                    disabled={disabled || !item.supported}
                    aria-disabled={!item.supported ? "true" : undefined}
                    title={item.blocker || item.label}
                    onClick={() => {
                      if (!disabled && item.supported && !isSelected) onSelect(item.row);
                    }}
                  >
                    {!item.supported && (
                      <AlertCircle size={11} aria-hidden="true" />
                    )}
                    <span>{item.label}</span>
                  </button>
                );
              })}
            </div>
          </div>
          {blockedVariantNotes.length > 0 && (
            <p className="algo-picker-variant-hint" role="note">
              {blockedVariantNotes.join("；")}
            </p>
          )}
        </div>
      )}

      {open &&
        container &&
        createPortal(
          <div
            ref={popoverRef}
            className="algo-picker-popover animate-popover"
            data-placement={placement}
            style={{
              left: position.left,
              top: position.top,
              width: position.width,
              maxHeight: position.maxHeight,
            }}
          >
            <div className="algo-picker-search">
              <Search
                size={13}
                className="algo-picker-search-icon"
                aria-hidden="true"
              />
              <input
                ref={searchRef}
                type="text"
                className="algo-picker-search-input"
                value={query}
                aria-label="搜索重建算法"
                aria-controls={listId}
                aria-activedescendant={activeOptionId}
                placeholder="搜索简称、中文定位或类别…"
                onChange={(e) => setQuery(e.target.value)}
                onKeyDown={(e) => handleNavigationKeyDown(e, true)}
              />
              {query && (
                <button
                  type="button"
                  className="algo-picker-search-clear"
                  aria-label="清空搜索"
                  onClick={() => {
                    setQuery("");
                    searchRef.current?.focus();
                  }}
                >
                  <X size={12} aria-hidden="true" />
                </button>
              )}
            </div>

            <div
              id={listId}
              role="listbox"
              aria-label={ariaLabel}
              className="algo-picker-list"
            >
              {filteredFamilies.length === 0 ? (
                <div className="algo-picker-empty">
                  {groupedItems.length === 0
                    ? "当前模态暂无可选算法"
                    : "未找到匹配的算法"}
                </div>
              ) : (
                filteredFamilies.map((group, groupIndex) => {
                  const groupHeaderId = `${uid}-grp-${groupIndex}`;
                  return (
                    <div
                      key={group.name}
                      className="algo-picker-group"
                      role="group"
                      aria-labelledby={groupHeaderId}
                    >
                      <div
                        id={groupHeaderId}
                        className="algo-picker-group-head"
                      >
                        <span>{group.name}</span>
                        <small>{group.items.length}</small>
                      </div>
                      {group.items.map((item) => {
                        runningIndex += 1;
                        const optionIndex = runningIndex;
                        const isSelected = item.algorithmId === algorithmId;
                        const isActive = activeIndex === optionIndex;
                        const isDisabled = !item.selectable;
                        return (
                          <div
                            key={item.algorithmId}
                            id={`${uid}-opt-${optionIndex}`}
                            role="option"
                            aria-selected={isSelected}
                            aria-disabled={isDisabled ? "true" : undefined}
                            className={`algo-picker-option${isActive ? " is-active" : ""}`}
                            onPointerDown={(e) => e.preventDefault()}
                            onPointerMove={() => {
                              if (!isDisabled) setActiveIndex(optionIndex);
                            }}
                            onClick={() => {
                              if (!isDisabled) selectItem(item);
                            }}
                          >
                            <span className="algo-picker-option-main">
                              <span className="algo-picker-option-row">
                                <span className="algo-picker-option-short">
                                  {item.shortName}
                                </span>
                                {item.subtitleZh && (
                                  <span className="algo-picker-option-sub">
                                    {item.subtitleZh}
                                  </span>
                                )}
                              </span>
                              {isDisabled && item.blocker && (
                                <small className="algo-picker-option-blocker">
                                  {item.blocker}
                                </small>
                              )}
                            </span>
                            {(item.variants.length > 1 || isSelected) && (
                              <span className="algo-picker-option-aside">
                                {item.variants.length > 1 && (
                                  <span className="algo-picker-variant-count">
                                    {item.variants.length} 变体
                                  </span>
                                )}
                                {isSelected && (
                                  <Check
                                    size={14}
                                    className="algo-picker-check"
                                    aria-hidden="true"
                                  />
                                )}
                              </span>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  );
                })
              )}
            </div>
          </div>,
          container,
        )}
    </div>
  );
}
