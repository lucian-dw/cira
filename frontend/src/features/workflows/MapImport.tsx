import { useContext, useEffect, useRef, useState } from "react";
import { Database, FileCheck, FolderOpen } from "lucide-react";
import { api, type Json } from "../../lib/api";
import { Choice, EditContext, NumberField, TextField } from "./Fields";

type Props = {
  dataset: Json;
  asset?: Json;
  environment: Json | null;
  projectId: string;
  onChange: (dataset: Json) => void;
  refresh: () => Promise<void>;
};

const importFormats: Record<string, {accept: string; label: string; description: string}> = {
  eit_case: {
    accept: ".npz,.h5,.hdf5",
    label: "NPZ / HDF5 电极测量算例",
    description: "载入有限元网格、电极、电流模式、目标与参考电压和有效测量掩膜。",
  },
  fttt_case: {
    accept: ".h5,.hdf5",
    label: "HDF5 首达走时算例",
    description: "载入换能器坐标、有效通道与首达走时。可选的参考声速图用于独立评价。",
  },
  property_map: {
    accept: ".npy,.mat",
    label: "NPY / MAT 数值声速图",
    description: "导入声速图：NPY、MAT v5/v7.3。请填写声速单位与像素间距。",
  },
  nbpslice2d: {
    accept: ".mat,.zip",
    label: "MAT / ZIP 数据集",
    description: "NBPslices2D · sos 声速场 · km/s → m/s · 内置间距 0.1 mm · 标签裁剪与补水",
  },
};

export default function MapImport({
  dataset,
  asset,
  environment,
  projectId,
  onChange,
  refresh,
}: Props) {
  const edit = useContext(EditContext);
  const [calibration, setCalibration] = useState(
    dataset.field_of_view_m ? "fov" : "spacing",
  );
  const [dragOver, setDragOver] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);
  const lock = useRef(false);
  const [file, setFile] = useState<File | null>(null);
  const [progress, setProgress] = useState<number | null>(null);
  const [inspection, setInspection] = useState<Json | null>(null);
  const [preview, setPreview] = useState<Json | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const upload = useRef<XMLHttpRequest | null>(null);
  const isCase = ["fttt_case", "eit_case"].includes(dataset.kind);
  const selection = JSON.stringify(dataset);
  const currentSelection = useRef(selection);
  currentSelection.current = selection;
  useEffect(() => () => upload.current?.abort(), []);
  useEffect(() => {
    setPreview(null);
  }, [selection]);
  useEffect(() => {
    setInspection(asset?.inspection ?? null);
  }, [asset?.id, asset?.inspection]);
  const set = (values: Json) => onChange({ ...dataset, ...values });
  const act = async (work: () => Promise<void>) => {
    if (lock.current) return;
    lock.current = true;
    setBusy(true);
    setError("");
    try {
      await work();
    } catch (e) {
      setError(String(e));
    } finally {
      lock.current = false;
      setBusy(false);
    }
  };
  const send = async () => {
    if (!file || !environment?.environment_id) return;
    const params = new URLSearchParams({
      filename: file.name,
      kind: dataset.kind,
      environment_id: environment.environment_id,
      project_id: projectId,
    });
    setProgress(0);
    try {
      const saved = await new Promise<Json>((resolve, reject) => {
        const request = new XMLHttpRequest();
        upload.current = request;
        request.open("POST", `/api/data-assets/upload?${params}`);
        request.setRequestHeader("X-Research-Client", "desktop");
        request.setRequestHeader("Content-Type", "application/octet-stream");
        request.upload.onprogress = (event) => {
          if (event.lengthComputable)
            setProgress(Math.round((event.loaded / event.total) * 100));
        };
        request.onload = () => {
          try {
            const value = JSON.parse(request.responseText);
            if (request.status >= 200 && request.status < 300) resolve(value);
            else reject(new Error(value.error ?? `HTTP ${request.status}`));
          } catch (e) {
            reject(e);
          }
        };
        request.onerror = () =>
          reject(
            new Error("传输中断，请先刷新数据列表确认是否已完成，再重试。"),
          );
        request.onabort = () => reject(new Error("上传已取消。"));
        request.send(file);
      });
      await refresh();
      if (currentSelection.current !== selection) return;
      set({ asset_id: saved.id });
      setFile(null);
      if (fileInput.current) fileInput.current.value = "";
      if (isCase) return;
      const checked = await api(`/data-assets/${saved.id}/inspect`, "POST", {});
      setInspection(checked.inspection);
    } finally {
      upload.current = null;
      setProgress(null);
    }
  };
  const isMap = dataset.kind === "property_map";
  const {accept, label, description} = importFormats[dataset.kind];
  const chooseFile = (next: File | null) => {
    if (next && !accept.split(",").some((ext) => next.name.toLowerCase().endsWith(ext))) {
      setError(
        `请选择 ${accept.replaceAll(",", " / ")} 文件。`,
      );
      return;
    }
    setError("");
    setFile(next);
  };
  return (
    <div className="experiment-map-import">
      <p className="experiment-source-note">
        {description}
      </p>
      <div
        className={`map-dropzone ${dragOver ? "is-dragover" : ""} ${file ? "has-file" : ""} ${asset && !file ? "is-linked" : ""}`}
        onDragOver={(event) => {
          event.preventDefault();
          if (!busy) setDragOver(true);
        }}
        onDragLeave={() => setDragOver(false)}
        onDrop={(event) => {
          event.preventDefault();
          setDragOver(false);
          if (!busy) chooseFile(event.dataTransfer.files[0] ?? null);
        }}
      >
        <input
          ref={fileInput}
          type="file"
          className="map-file-input-sr"
          tabIndex={-1}
          aria-label="选择数值数据文件"
          accept={accept}
          disabled={busy}
          onChange={(event) => chooseFile(event.target.files?.[0] ?? null)}
        />
        <div className="map-dropzone-main">
          <span className="map-dropzone-icon" aria-hidden="true">
            {file || asset ? <FileCheck size={18} /> : <FolderOpen size={18} />}
          </span>
          <div className="map-dropzone-copy">
            <strong>
              {file
                ? `${file.name} · ${(file.size / 1024 / 1024).toFixed(1)} MiB`
                : asset
                  ? asset.name
                  : `选择或拖入 ${label}`}
            </strong>
            <small>
              {asset && !file ? "已关联 · " : "上传到 · "}
              {environment?.display_name ?? "当前工作空间"}
            </small>
          </div>
        </div>
        <div className="map-dropzone-actions">
          <button
            type="button"
            className="secondary"
            disabled={busy}
            onClick={() => fileInput.current?.click()}
          >
            {asset ? "更换文件" : "选择文件"}
          </button>
          {file && (
            <button
              type="button"
              className="primary"
              disabled={busy || !environment?.environment_id}
              onClick={() => void act(send)}
            >
              上传到此工作空间
            </button>
          )}
          {asset && !file && !isCase && (
            <button
              type="button"
              className="secondary"
              disabled={busy}
              onClick={() =>
                void act(async () => {
                  const value = await api(
                    `/data-assets/${asset.id}/inspect`,
                    "POST",
                    {},
                  );
                  if (currentSelection.current === selection)
                    setInspection(value.inspection);
                })
              }
            >
              <Database size={13} aria-hidden="true" />
              读取文件信息
            </button>
          )}
        </div>
      </div>
      {progress !== null && (
        <div className="map-progress-card" role="status">
          <div className="map-progress-head">
            <span>
              {progress === 100
                ? "传输完成，正在登记数据…"
                : `正在上传 ${progress}%`}
            </span>
            <button
              type="button"
              className="text-link"
              onClick={() => upload.current?.abort()}
            >
              取消上传
            </button>
          </div>
          <progress value={progress} max={100} aria-label="数据上传进度" />
        </div>
      )}
      {!!inspection?.arrays?.length && (
        <div className="map-inspection-bar">
          <span className="map-inspection-label">
            检测到的数组{isMap ? "（点击名称选用）" : ""}
          </span>
          <div className="map-array-chips">
            {inspection?.arrays.map((array: Json, index: number) => (
              <button
                key={index}
                type="button"
                className={`map-array-chip ${dataset.dataset_name === array.name ? "is-selected" : ""}`}
                disabled={!isMap || !array.name || busy}
                aria-pressed={dataset.dataset_name === array.name}
                onClick={() => set({ dataset_name: array.name })}
              >
                <code>{array.name ?? "NPY"}</code>
                <span>
                  {array.shape.join(" × ")} · {array.dtype}
                </span>
              </button>
            ))}
          </div>
        </div>
      )}
      {isMap && (
        <>
          <TextField
            label="MAT 声速变量"
            value={dataset.dataset_name ?? ""}
            hint="MAT 必填，可先读取文件信息；NPY 无需填写。选择存储轴次序，不进行隐式转置。"
            onChange={(dataset_name) =>
              set({ dataset_name: dataset_name || null })
            }
          />
          <Choice
            label="声速单位"
            value={dataset.sound_speed_units}
            options={[
              { value: "m/s", label: "m/s" },
              { value: "km/s", label: "km/s" },
            ]}
            onChange={(sound_speed_units) => set({ sound_speed_units })}
          />
          <Choice
            label="源数组空间轴次序"
            value={dataset.image_axes}
            options={[
              { value: "yx", label: "y, x（行、列）" },
              { value: "xy", label: "x, y（转置）" },
            ]}
            onChange={(image_axes) => set({ image_axes })}
          />
          <Choice
            label="源图物理标定"
            value={calibration}
            options={[
              { value: "spacing", label: "源像素间距 (dy, dx)" },
              { value: "fov", label: "源视野 (高度, 宽度)" },
            ]}
            onChange={(value) => {
              edit.clearText("dataset.source_spacing_m");
              edit.clearText("dataset.field_of_view_m");
              setCalibration(value);
              set({ source_spacing_m: null, field_of_view_m: null });
            }}
          />
          {calibration === "fov" ? (
            <NumberField
              name="dataset.field_of_view_m"
              label="源图视野（高度、宽度）"
              unit="m"
              value={dataset.field_of_view_m}
              list
              length={2}
              exclusiveMin={0}
              onChange={(field_of_view_m) => set({ field_of_view_m })}
            />
          ) : (
            <NumberField
              name="dataset.source_spacing_m"
              label="源像素间距（dy、dx）"
              unit="m"
              value={dataset.source_spacing_m}
              list
              length={2}
              exclusiveMin={0}
              hint="使用实际标定值。改变重建像素数时保持物理视野，不沿用输出像素间距。"
              onChange={(source_spacing_m) => set({ source_spacing_m })}
            />
          )}
          <details className="experiment-disclosure">
            <summary>切片、预处理与合成环阵</summary>
            <Choice
              label="三维数组切片轴"
              value={String(dataset.sample_axis)}
              options={[0, 1, 2].map((v) => ({
                value: String(v),
                label: String(v),
              }))}
              onChange={(v) => set({ sample_axis: Number(v) })}
            />
            <NumberField
              name="dataset.sample_index"
              label="三维数组切片索引（二维留空）"
              value={dataset.sample_index}
              nullable
              integer
              min={0}
              onChange={(sample_index) => set({ sample_index })}
            />
            <NumberField
              name="dataset.crop_pixels"
              label="裁剪 [y0, y1) × [x0, x1)"
              value={dataset.crop_pixels}
              nullable
              list
              length={4}
              integer
              min={0}
              onChange={(crop_pixels) => set({ crop_pixels })}
            />
            <NumberField
              name="dataset.water_padding_pixels"
              label="对称补水像素（y、x）"
              value={dataset.water_padding_pixels ?? [0, 0]}
              list
              length={2}
              integer
              min={0}
              onChange={(water_padding_pixels) => set({ water_padding_pixels })}
            />
            <NumberField
              name="dataset.reference_sound_speed_mps"
              label="水背景 / 参考声速"
              unit="m/s"
              value={dataset.reference_sound_speed_mps}
              exclusiveMin={0}
              onChange={(reference_sound_speed_mps) =>
                set({ reference_sound_speed_mps })
              }
            />
            <NumberField
              name="dataset.ring_radius_m"
              label="环半径（留空自动包围视野）"
              unit="m"
              value={dataset.ring_radius_m}
              nullable
              exclusiveMin={0}
              onChange={(ring_radius_m) => set({ ring_radius_m })}
            />
            <NumberField
              name="dataset.ring_center_m"
              label="环中心（y、x）"
              unit="m"
              value={dataset.ring_center_m ?? [0, 0]}
              list
              length={2}
              onChange={(ring_center_m) => set({ ring_center_m })}
            />
            <NumberField
              name="dataset.ring_start_angle_deg"
              label="环起始角（从 +x 方向）"
              unit="°"
              value={dataset.ring_start_angle_deg ?? 0}
              onChange={(ring_start_angle_deg) => set({ ring_start_angle_deg })}
            />
            {[
              ["flip_y", "上下翻转"],
              ["flip_x", "左右翻转"],
              ["anti_alias", "降采样前高斯抗混叠"],
            ].map(([name, label]) => (
              <label key={name}>
                <input
                  type="checkbox"
                  checked={dataset[name] ?? name === "anti_alias"}
                  onChange={(e) => set({ [name]: e.target.checked })}
                />{" "}
                {label}
              </label>
            ))}
          </details>
          <button
            type="button"
            className="secondary"
            disabled={!asset || busy}
            onClick={() =>
              void act(async () => {
                const result = await api(
                  `/data-assets/${asset!.id}/preview`,
                  "POST",
                  dataset,
                );
                if (currentSelection.current !== selection) return;
                setPreview({
                  ...result.preview,
                  url: `/api/data-assets/${asset!.id}/preview?t=${Date.now()}`,
                });
              })
            }
          >
            预览物理网格与环阵
          </button>
          {preview && (
            <figure className="map-preview-card">
              <img
                src={preview.url}
                alt="处理后的声速图、毫米坐标与合成环阵叠加预览"
              />
              <figcaption>
                {preview.shape.join(" × ")}；视野{" "}
                {preview.field_of_view_m
                  .map((v: number) => (v * 1000).toFixed(2))
                  .join(" × ")}{" "}
                mm；声速 {preview.minimum_mps.toFixed(2)}–
                {preview.maximum_mps.toFixed(2)} m/s
              </figcaption>
            </figure>
          )}
        </>
      )}
      {error && (
        <p role="alert" className="experiment-error">
          {error}
        </p>
      )}
    </div>
  );
}
