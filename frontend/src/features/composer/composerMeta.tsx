import {
  Aperture,
  Layers3,
  ScanLine,
  ShieldCheck,
  UserCheck,
  Waves,
  Zap,
} from "lucide-react";

export type PolicyMeta = {
  Icon: typeof ShieldCheck;
  name: string;
  desc: string;
  risk?: boolean;
};

export function SlimReturnIcon() {
  return (
    <svg
      width="18"
      height="12"
      viewBox="0 0 20 13"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M17.5 2v5a2 2 0 0 1-2 2H3" />
      <path d="M6.2 6.2 2.8 9 6.2 11.8" />
    </svg>
  );
}

export const POLICY_META: Record<string, PolicyMeta> = {
  ask_me: {
    Icon: UserCheck,
    name: "Ask-me",
    desc: "新增的写入与命令权限由你确认",
  },
  auto_review: {
    Icon: ShieldCheck,
    name: "Auto-review",
    desc: "由独立审查模型自动核验安全边界",
  },
  full_access: {
    Icon: Zap,
    name: "Full access",
    desc: "在已授权的项目环境中自动执行",
    risk: true,
  },
};

export function effortBars(effort: string | null | undefined): number {
  const e = (effort ?? "").toLowerCase();
  if (e === "none") return 0;
  if (e === "high" || e === "max") return 3;
  if (e === "medium" || e === "med") return 2;
  return 1;
}

export function formatEffortLabel(effort: string | null | undefined): string {
  const e = (effort ?? "").toLowerCase();
  if (!e || e === "none" || e === "default") return "Auto";
  if (e === "low") return "Low";
  if (e === "medium") return "Med";
  if (e === "high") return "High";
  return effort!;
}

export type ExperimentModalityId =
  | "ct"
  | "mri"
  | "deconvolution"
  | "usct"
  | "fttt"
  | "eit";

export const EXPERIMENT_MODALITIES: ReadonlyArray<{
  id: ExperimentModalityId;
  label: string;
  desc: string;
  Icon: typeof ScanLine;
}> = [
  {
    id: "ct",
    label: "CT 重建",
    desc: "平行束 / 扇束 / 锥束 X 射线断层重建",
    Icon: ScanLine,
  },
  {
    id: "mri",
    label: "MRI 重建",
    desc: "欠采样 k-space 并行成像与压缩感知",
    Icon: Layers3,
  },
  {
    id: "deconvolution",
    label: "图像反卷积",
    desc: "已知 PSF 复原与盲反卷积求解",
    Icon: Aperture,
  },
  {
    id: "eit",
    label: "电阻抗层析 (EIT)",
    desc: "由边界电压和注入电流重建电导率",
    Icon: Zap,
  },
  {
    id: "fttt",
    label: "首达走时层析 (FTTT)",
    desc: "由首达走时与换能器位置重建二维声速",
    Icon: Waves,
  },
  {
    id: "usct",
    label: "超声 CT (USCT)",
    desc: "走时层析、Born 散射与全波形反演",
    Icon: Waves,
  },
];
