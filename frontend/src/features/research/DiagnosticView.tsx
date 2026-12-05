import { useEffect, useRef, useState } from "react";
import { api, type Json } from "../../lib/api";
import { diagnosticDisplayLabel } from "../../lib/resultPresentation";
import { formatNumber } from "../../lib/numberDisplay";
import Select from "../../components/ui/Select";

const fields = [
  { value: "image", label: "重建" },
  { value: "reference", label: "参考真值" },
  { value: "error", label: "真值误差" },
  { value: "difference", label: "相对基线" },
  { value: "residual", label: "观测残差" },
];
const reasons: Record<string, string> = {
  no_published_arrays: "尚无公开数值制品。",
  reference_unavailable: "参考真值不可用。",
  baseline_arrays_unavailable: "基线数值制品不可用。",
  residual_unavailable: "观测残差未发布。",
};

export function EvidenceCurve({
  values,
  xs,
  label,
  unit = "",
}: {
  values: number[];
  xs: number[];
  label: string;
  unit?: string;
}) {
  const points = values
    .map((value, index) => ({ value, x: xs[index] }))
    .filter(
      (point) => Number.isFinite(point.value) && Number.isFinite(point.x),
    );
  if (!points.length)
    return <p className="experiment-muted">{label}：暂无数值记录。</p>;
  const low = Math.min(...points.map((point) => point.value)),
    high = Math.max(...points.map((point) => point.value));
  const start = points[0].x,
    end = points.at(-1)!.x;
  return (
    <figure className="research-curve">
      <figcaption>
        {label} · {unit}
      </figcaption>
      <svg
        viewBox="0 0 600 150"
        role="img"
        aria-label={`${label}，${points.length} 个数值点，范围 ${low} 至 ${high} ${unit}`}
      >
        <line x1="45" y1="116" x2="580" y2="116" className="numerical-axis" />
        <polyline
          fill="none"
          className="numerical-line"
          points={points
            .map(
              (point) =>
                `${45 + (535 * (point.x - start)) / (end - start || 1)},${110 - (85 * (point.value - low)) / (high - low || 1)}`,
            )
            .join(" ")}
        />
        <text x="5" y="18">
          {formatNumber(high)}
        </text>
        <text x="5" y="110">
          {formatNumber(low)}
        </text>
        <text x="45" y="138">
          {formatNumber(start)}
        </text>
        <text x="580" y="138" textAnchor="end">
          {formatNumber(end)}
        </text>
      </svg>
    </figure>
  );
}

function ArrayImage({
  view,
  range,
  title,
  signed,
  zoom,
  profileY,
}: {
  view?: Json;
  range?: number[];
  title: string;
  signed: boolean;
  zoom: number;
  profileY: number;
}) {
  const canvas = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const element = canvas.current;
    if (!element || view?.status !== "available" || !range) return;
    const context = element.getContext("2d");
    if (!context) return;
    const rows = view.data as (number | null)[][];
    const height = rows.length,
      width = rows[0].length;
    element.width = width;
    element.height = height;
    const pixels = context.createImageData(width, height);
    rows.forEach((row, y) =>
      row.forEach((value, x) => {
        const at = ((height - 1 - y) * width + x) * 4;
        const t =
          value === null
            ? 0
            : Math.max(
                0,
                Math.min(1, (value - range[0]) / (range[1] - range[0] || 1)),
              );
        const rgb = signed
          ? t < 0.5
            ? [245 * t * 2, 100 + 145 * t * 2, 245]
            : [245, 245 - (t - 0.5) * 390, 245 - (t - 0.5) * 390]
          : [234 - 205 * t, 244 - 133 * t, 238 - 143 * t];
        pixels.data.set([...rgb.map(Math.round), value === null ? 0 : 255], at);
      }),
    );
    context.putImageData(pixels, 0, 0);
    if (view.field !== "residual") {
      context.strokeStyle = "#233e35";
      context.setLineDash([3, 3]);
      context.beginPath();
      context.moveTo(0, height * (1 - profileY));
      context.lineTo(width, height * (1 - profileY));
      context.stroke();
    }
  }, [view, range?.[0], range?.[1], signed, profileY]);
  if (view?.status !== "available")
    return (
      <p className="experiment-muted">
        {title}：{reasons[view?.reason] ?? "暂无图像。"}
      </p>
    );
  const extent = view.extent;
  return (
    <figure className="research-array">
      <figcaption>{title}</figcaption>
      <div className="research-array-scroll">
        <canvas
          ref={canvas}
          aria-label={`${title}，范围 ${range?.join(" 至 ")} ${view.units}`}
          style={{
            width: `${zoom * 100}%`,
            aspectRatio: `${extent[1] - extent[0]} / ${extent[3] - extent[2]}`,
          }}
        />
      </div>
      <div
        className={`research-colorbar ${signed ? "is-signed" : ""}`}
        aria-hidden="true"
      />
      <p className="experiment-source-note">
        色标 {range?.map((value) => formatNumber(value)).join(" 至 ")}{" "}
        {view.units}
      </p>
      <p className="experiment-source-note">
        x:{" "}
        {extent
          .slice(0, 2)
          .map((value: number) => formatNumber(value))
          .join(" 至 ")}{" "}
        · y:{" "}
        {extent
          .slice(2)
          .map((value: number) => formatNumber(value))
          .join(" 至 ")}{" "}
        {view.coordinate_units}
      </p>
    </figure>
  );
}

export default function DiagnosticView({
  studyId,
  runId,
  baselineId,
  runName,
  baselineName,
  revision,
  onEvidence,
}: {
  studyId: string;
  runId: string;
  baselineId: string;
  runName: string;
  baselineName: string;
  revision: string;
  onEvidence?: (evidence: Json) => void;
}) {
  const [field, setField] = useState("image"),
    [scale, setScale] = useState("shared");
  const [zoom, setZoom] = useState(1),
    [profileY, setProfileY] = useState(0.5);
  const [data, setData] = useState<{
    current: Json;
    baseline: Json | null;
    descriptor: Json;
  } | null>(null);
  const [profile, setProfile] = useState<Json | null>(null);
  const [error, setError] = useState("");
  const endpoint = `/studies/${encodeURIComponent(studyId)}`;
  useEffect(() => {
    setData(null);
    setError("");
    setProfile(null);
    if (!runId) return;
    const abort = new AbortController();
    const query = new URLSearchParams({
      run_id: runId,
      field,
      max_size: "256",
    });
    if (baselineId) query.set("baseline_id", baselineId);
    void Promise.all([
      api(
        `${endpoint}/diagnostic-view?${query}`,
        "GET",
        undefined,
        abort.signal,
      ),
      baselineId
        ? api(
            `${endpoint}/diagnostic-view?${new URLSearchParams({ run_id: baselineId, max_size: "256" })}`,
            "GET",
            undefined,
            abort.signal,
          )
        : null,
      api(
        `${endpoint}/diagnostic-descriptor?run_id=${encodeURIComponent(runId)}`,
        "GET",
        undefined,
        abort.signal,
      ),
    ])
      .then(([current, baseline, descriptor]) => {
        if (!abort.signal.aborted) setData({ current, baseline, descriptor });
      })
      .catch((value) => {
        if (!abort.signal.aborted) setError(String(value));
      });
    return () => abort.abort();
  }, [endpoint, runId, baselineId, field, revision]);
  useEffect(() => {
    setProfile(null);
    const spatial = data?.descriptor.spatial;
    if (
      !spatial ||
      data?.current.status !== "available" ||
      field === "residual"
    )
      return;
    const abort = new AbortController();
    const timer = setTimeout(() => {
      const [dy, dx] = spatial.spacing ?? spatial.spacing_m,
        [y0, x0] = spatial.origin ?? spatial.origin_m;
      const y = y0 + (0.5 + profileY * (data.current.shape[0] - 1)) * dy;
      const query = new URLSearchParams({
        run_id: runId,
        field,
        start: JSON.stringify([x0 + 0.5 * dx, y]),
        end: JSON.stringify([x0 + (data.current.shape[1] - 0.5) * dx, y]),
        samples: "256",
      });
      if (baselineId) query.set("baseline_id", baselineId);
      void api(`${endpoint}/profile?${query}`, "GET", undefined, abort.signal)
        .then((value) => {
          if (!abort.signal.aborted) setProfile({ ...value, y });
        })
        .catch((value) => {
          if (!abort.signal.aborted) setError(String(value));
        });
    }, 120);
    return () => {
      clearTimeout(timer);
      abort.abort();
    };
  }, [endpoint, runId, baselineId, field, profileY, data]);
  const [traceMetric, setTraceMetric] = useState("objective");
  const traceLabels: Record<string, string> = {
    objective: "目标函数（按求解器定义）",
    data_misfit: "数据失配（按求解器定义）",
    residual_norm: "训练观测残差范数",
    relative_residual: "训练观测相对残差",
    validation_relative_residual: "留出观测相对残差",
  };
  const trace: Json[] = data?.descriptor.dynamics?.records ?? [];
  const traceKeys = Object.keys(traceLabels).filter((key) =>
    trace.some((row) => Number.isFinite(row[key])),
  );
  const displayedTrace = traceKeys.includes(traceMetric)
    ? traceMetric
    : traceKeys[0];
  const tracePoints = trace.filter(
    (row) =>
      Number.isFinite(row[displayedTrace]) &&
      Number.isFinite(row.iteration ?? row.iter),
  );
  const current = data?.current,
    baseline = data?.baseline;
  const signed = ["error", "difference", "residual"].includes(field);
  const ranges = [current?.range, baseline?.range].filter(
    Boolean,
  ) as number[][];
  const bound = current?.range ? Math.max(...current.range.map(Math.abs)) : 0;
  const range = signed
    ? [-bound, bound]
    : scale === "shared" && ranges.length
      ? [
          Math.min(...ranges.map((row) => row[0])),
          Math.max(...ranges.map((row) => row[1])),
        ]
      : current?.range;
  return (
    <section className="research-diagnostics" aria-label="数值诊断">
      {data?.descriptor.display && <p className="experiment-source-note">{diagnosticDisplayLabel(data.descriptor.display)}</p>}
      <div className="research-toolbar">
        <label>
          视图
          <Select
            aria-label="诊断视图"
            value={field}
            onValueChange={setField}
            options={fields}
          />
        </label>
        <label>
          色标
          <Select
            aria-label="图像色标"
            value={scale}
            onValueChange={setScale}
            options={[
              { value: "shared", label: "共同范围" },
              { value: "local", label: "当前范围" },
            ]}
          />
        </label>
        <button
          type="button"
          className="secondary"
          onClick={() => setZoom((old) => Math.min(4, old + 0.5))}
        >
          放大
        </button>
        <button
          type="button"
          className="secondary"
          onClick={() => {
            setZoom(1);
            setProfileY(0.5);
          }}
        >
          复位
        </button>
        {onEvidence && (
          <button
            type="button"
            className="secondary"
            disabled={current?.status !== "available"}
            onClick={() =>
              onEvidence({
                run_id: runId,
                field,
                baseline_id: baselineId,
                profile_y: profileY,
                source_refs: current?.source_refs,
              })
            }
          >
            将此证据放入对话
          </button>
        )}
      </div>
      {error && (
        <p className="experiment-error" role="alert">
          {error}
        </p>
      )}
      {runId && !data && !error && (
        <p className="experiment-muted">正在读取数值制品…</p>
      )}
      {data && (
        <>
          <div className="research-images">
            {baselineId && (
              <ArrayImage
                view={baseline ?? undefined}
                range={signed || scale === "local" ? baseline?.range : range}
                title={`基线重建 · ${baselineName}`}
                signed={false}
                zoom={zoom}
                profileY={profileY}
              />
            )}
            <ArrayImage
              view={current}
              range={range}
              title={`${fields.find((entry) => entry.value === field)?.label} · ${runName}`}
              signed={signed}
              zoom={zoom}
              profileY={profileY}
            />
          </div>
          {current?.status === "available" && field !== "residual" && (
            <label className="research-profile-control">
              物理剖面位置
              <input
                type="range"
                min="0"
                max="100"
                value={profileY * 100}
                onChange={(event) =>
                  setProfileY(Number(event.target.value) / 100)
                }
              />
              <span>
                {profile
                  ? `y = ${formatNumber(profile.y)} ${profile.coordinate_units}`
                  : "正在读取剖面…"}
              </span>
            </label>
          )}
          {profile && (
            <EvidenceCurve
              values={profile.values ?? []}
              xs={profile.x ?? []}
              label={`物理剖面 · 横轴距离 (${profile.coordinate_units})`}
              unit={profile.units}
            />
          )}
          {traceKeys.length ? (
            <>
              <div className="research-inline-control">
                <label>
                  原生收敛指标
                  <Select
                    aria-label="原生收敛指标"
                    value={displayedTrace}
                    onValueChange={setTraceMetric}
                    options={traceKeys.map((key) => ({
                      value: key,
                      label: traceLabels[key],
                    }))}
                  />
                </label>
              </div>
              <EvidenceCurve
                values={tracePoints.map((row) => row[displayedTrace])}
                xs={tracePoints.map((row) => row.iteration ?? row.iter)}
                label={`原生迭代 · ${traceLabels[displayedTrace]}`}
                unit={
                  displayedTrace.includes("relative")
                    ? "无量纲"
                    : "按求解器定义"
                }
              />
            </>
          ) : (
            <p className="experiment-muted">此结果未提供原生逐步收敛记录。</p>
          )}
          {data.descriptor.spectrum && (
            <EvidenceCurve
              values={data.descriptor.spectrum.radial_energy ?? []}
              xs={data.descriptor.spectrum.frequency ?? []}
              label={`径向频谱 · 横轴 ${data.descriptor.spectrum.units ?? "单位未报告"}`}
            />
          )}
          <details className="experiment-disclosure">
            <summary>数值制品与来源记录</summary>
            <pre>{JSON.stringify(data.descriptor, null, 2)}</pre>
          </details>
        </>
      )}
    </section>
  );
}
