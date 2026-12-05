import { CopyButton } from "../lib/Markdown";

export default function RecordId({
  label,
  value,
}: {
  label: string;
  value?: string;
}) {
  if (!value) return null;
  return (
    <div className="record-id">
      <span>{label}</span>
      <code title={value}>{value}</code>
      <CopyButton text={value} label={`复制${label}`} />
    </div>
  );
}
