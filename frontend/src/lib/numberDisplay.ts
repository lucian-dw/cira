/** Display policy only. Source values, arithmetic and ranking retain their precision. */
export const DISPLAY_REVISION = "scientific-display-v2";
export const regionLabels: Record<string, string> = {
  measurement_mask: "有效电压测量",
  foreground: "前景组织", full_image: "全图", background: "背景水域",
};

const voltageMetrics = ["voltage.rmse", "voltage.difference_rmse"] as const;
const imageMetrics = ["image.rmse", "image.psnr", "image.ssim"] as const;

export function resultMetricKeys(primary?: string): readonly string[] {
  return primary?.startsWith("voltage.") ? voltageMetrics : imageMetrics;
}

export function metricLabel(key: string): string {
  if (key === "voltage.rmse") return "电压 RMSE";
  if (key === "voltage.difference_rmse") return "差分电压 RMSE";
  return key.replace(/^image\./, "").toUpperCase();
}

function significant(value: number, digits: number): string {
  const parts = value.toPrecision(digits).split("e");
  const mantissa = parts[0].includes(".") ? parts[0].replace(/0+$/, "").replace(/\.$/, "") : parts[0];
  return mantissa + (parts[1] ? "e" + parts[1].replace(/^([+-])0+/, "$1") : "");
}

export function formatNumber(value: unknown, metric = ""): string {
  if (typeof value === "string") return ({ "+infinity": "∞", "-infinity": "−∞", nan: "未定义" } as Record<string, string>)[value] ?? value;
  if (value == null) return "—";
  if (typeof value !== "number") return String(value);
  if (!Number.isFinite(value)) return "—";
  const key = metric.startsWith("voltage.") ? "rmse" : metric.toLowerCase().replace(/^image\./, "");
  if (["ssim", "ms_ssim", "ms-ssim"].includes(key)) return (value || 0).toFixed(4);
  if (key === "psnr") return (value || 0).toFixed(2);
  if (["count", "pixels", "pixel_count", "iterations", "seed", "num_cases"].includes(key) && Number.isInteger(value)) return String(value);
  if (value === 0) return "0";
  const digits = ["rmse", "mae", "mse", "bias", "relative_l2", "elapsed_seconds", "duration"].includes(key) ? 4 : 6;
  if (Math.abs(value) < .001 || Math.abs(value) >= 1e6) {
    const [mantissa, exponent] = value.toExponential(digits - 1).split("e");
    return mantissa.replace(/0+$/, "").replace(/\.$/, "") + "e" + exponent;
  }
  return significant(value, digits);
}

export function exactNumber(value: unknown): string {
  if (value == null) return "—";
  if (typeof value === "number" && !Number.isFinite(value)) return "非有限数值";
  return String(value);
}
