import { useState } from "react";
import { BookOpen, Database, FolderOpen, RefreshCw } from "lucide-react";
import Select from "../../components/ui/Select";
import type { Json } from "../../lib/api";
import { Dialog } from "../Sheets";
import DatasetActions from "./DatasetActions";
import DatasetDetails from "./DatasetDetails";
import PublicDatasetCatalog from "./PublicDatasetCatalog";
import { modalityBadgeLabel, type Dataset, type DraftPreset } from "./types";
import "./datasetBoard.css";

export default function DatasetBoard({
  projectId,
  projectName,
  assets,
  preferredId,
  loading,
  stale,
  onRefresh,
  onAssetChange,
  creatingExperiment = false,
  onCreateExperimentFromAsset,
}: {
  projectId: string;
  projectName: string;
  assets: Json[];
  preferredId?: string;
  loading: boolean;
  stale: boolean;
  onRefresh: () => Promise<void>;
  onAssetChange?: (asset: Dataset) => void;
  creatingExperiment?: boolean;
  onCreateExperimentFromAsset?: (preset: DraftPreset, datasetName: string) => Promise<boolean>;
}) {
  const [open, setOpen] = useState(false);
  const [activeTab, setActiveTab] = useState<"mounted" | "public">("mounted");
  const [showArchived, setShowArchived] = useState(false);
  const [selectedId, setSelectedId] = useState<string>();
  const [refreshing, setRefreshing] = useState(false);
  const [refreshSeq, setRefreshSeq] = useState(0);

  const projectAssets = assets.filter(
    (asset): asset is Dataset =>
      asset.project_id === projectId &&
      typeof asset.id === "string" &&
      typeof asset.name === "string",
  );
  const mountedCount = projectAssets.filter(asset => !asset.archived).length;
  const datasets = projectAssets.filter(asset => Boolean(asset.archived) === showArchived);
  const selected =
    datasets.find((asset) => asset.id === (selectedId ?? preferredId)) ?? datasets[0];

  const handleOpen = () => {
    setSelectedId(undefined);
    setShowArchived(false);
    setActiveTab("mounted");
    setOpen(true);
    void onRefresh();
  };

  const handleCreateFromBoard = onCreateExperimentFromAsset
    ? async (preset: DraftPreset, datasetName: string) => {
        const created = await onCreateExperimentFromAsset(preset, datasetName);
        if (created) setOpen(false);
      }
    : undefined;

  return (
    <>
      <button
        type="button"
        className="rail-toggle-pill dataset-board-trigger"
        aria-label="数据看板"
        title="数据看板"
        onClick={handleOpen}
      >
        <Database size={14} aria-hidden="true" />
        <span>数据看板</span>
      </button>
      {open && (
        <Dialog title="数据看板" wide onClose={() => setOpen(false)}>
          <div className="sheet-body dataset-board">
            <div className="dataset-board-tabs-bar">
              <div className="dataset-board-tabs" role="tablist" aria-label="数据看板视图">
                <button
                  type="button"
                  role="tab"
                  id="dataset-board-tab-mounted"
                  aria-controls="dataset-board-panel-mounted"
                  aria-selected={activeTab === "mounted"}
                  className={
                    "dataset-board-tab" + (activeTab === "mounted" ? " is-active" : "")
                  }
                  onClick={() => setActiveTab("mounted")}
                >
                  <FolderOpen size={14} aria-hidden="true" />
                  <span>已挂载数据</span>
                  <em className="dataset-tab-count">{mountedCount}</em>
                </button>
                <button
                  type="button"
                  role="tab"
                  id="dataset-board-tab-public"
                  aria-controls="dataset-board-panel-public"
                  aria-selected={activeTab === "public"}
                  className={
                    "dataset-board-tab" + (activeTab === "public" ? " is-active" : "")
                  }
                  onClick={() => setActiveTab("public")}
                >
                  <BookOpen size={14} aria-hidden="true" />
                  <span>公开数据集参考</span>
                </button>
              </div>

              {activeTab === "mounted" && (
                <div className="dataset-board-bar-actions">
                  <span className="dataset-board-project-chip" title={projectName}>
                    {projectName}
                  </span>
                  <button type="button" className="dataset-refresh-btn" aria-pressed={showArchived}
                    onClick={() => { setShowArchived(!showArchived); setSelectedId(undefined); }}>
                    {showArchived ? "返回已挂载" : "已归档"}
                  </button>
                  <button
                    type="button"
                    className="dataset-refresh-btn"
                    disabled={refreshing}
                    onClick={async () => {
                      setRefreshing(true);
                      try {
                        await onRefresh();
                        setRefreshSeq((n) => n + 1);
                      } finally {
                        setRefreshing(false);
                      }
                    }}
                  >
                    <RefreshCw
                      size={13}
                      aria-hidden="true"
                      className={refreshing ? "spinner" : ""}
                    />
                    <span>{refreshing ? "正在刷新…" : "刷新"}</span>
                  </button>
                </div>
              )}
            </div>

            {activeTab === "public" ? (
              <div
                id="dataset-board-panel-public"
                role="tabpanel"
                aria-labelledby="dataset-board-tab-public"
                className="dataset-board-scroll-panel"
              >
                <PublicDatasetCatalog />
              </div>
            ) : (
              <div
                id="dataset-board-panel-mounted"
                role="tabpanel"
                aria-labelledby="dataset-board-tab-mounted"
                className="dataset-board-mounted-panel"
              >
                {stale && (
                  <p role="status" className="dataset-board-warning">
                    暂时无法刷新数据目录，可以点击右上角刷新重试。
                  </p>
                )}

                {datasets.length === 0 ? (
                  <div className="dataset-empty-state" role="status">
                    <Database size={26} aria-hidden="true" />
                    <h3>
                      {loading || refreshing ? "正在读取项目数据集…" : showArchived ? "暂无已归档数据集" : "当前项目尚未挂载数据集"}
                    </h3>
                    {!showArchived && <p>
                      {loading || refreshing
                        ? "请稍候，正在同步当前项目已登记的科学数据资产。"
                        : "你可以在实验配置卡中上传或登记本机/服务器已有的数据路径，也可以先查阅各算法库推荐的经典公开数据集。"}
                    </p>}
                    {!showArchived && !loading && !refreshing && (
                      <button
                        type="button"
                        className="dataset-create-exp-btn"
                        onClick={() => setActiveTab("public")}
                      >
                        <BookOpen size={14} aria-hidden="true" />
                        <span>浏览公开数据集参考</span>
                      </button>
                    )}
                  </div>
                ) : (
                  <div className="dataset-mounted-layout">
                    <aside className="dataset-mounted-list" aria-label={showArchived ? "项目已归档数据集" : "项目已挂载数据集"}>
                      <div className="dataset-mounted-mobile-select">
                        <Select
                          aria-label="选择数据集"
                          value={selected?.id ?? ""}
                          options={datasets.map((asset) => ({
                            value: asset.id,
                            label: asset.name,
                          }))}
                          onValueChange={setSelectedId}
                        />
                      </div>
                      <ul className="dataset-mounted-items">
                        {datasets.map((asset) => {
                          const isSelected = asset.id === selected?.id;
                          return (
                            <li key={asset.id}>
                              <button
                                type="button"
                                className={
                                  "dataset-mounted-item" + (isSelected ? " is-selected" : "")
                                }
                                aria-current={isSelected ? "true" : undefined}
                                onClick={() => setSelectedId(asset.id)}
                              >
                                <span className="dataset-mounted-item-name" title={asset.name}>
                                  {asset.name}
                                </span>
                                <span className="dataset-mounted-item-meta">
                                  <span className="ds-badge ds-badge-domain is-xs">
                                    {modalityBadgeLabel(asset.library_id)}
                                  </span>
                                  <span>{asset.archived ? "已归档" : asset.source_attachment ? "会话上传" : "已登记"}</span>
                                </span>
                              </button>
                            </li>
                          );
                        })}
                      </ul>
                    </aside>

                    {selected && (
                      <DatasetDetails
                        key={selected.id}
                        dataset={selected}
                        refreshSeq={refreshSeq}
                        creatingExperiment={creatingExperiment}
                        onCreateExperiment={selected.archived ? undefined : handleCreateFromBoard}
                        actions={<DatasetActions dataset={selected} onChange={asset => {
                          onAssetChange?.(asset);
                          void onRefresh();
                        }} />}
                      />
                    )}
                  </div>
                )}
              </div>
            )}
          </div>
        </Dialog>
      )}
    </>
  );
}
