import type { Intent, Project } from "../../lib/api";
import type { Detail } from "../Conversation";

function toolError(step: Intent): string {
  const result = step.result;
  if (!result) return "";
  const detail = result.diagnostic?.detail ?? result.error?.detail ?? result.error;
  return typeof detail === "string" ? detail : "";
}

export default function ToolAccessNotice({ steps, project, openDetail }: {
  steps: Intent[];
  project: Project;
  openDetail: (detail: Detail) => void;
}) {
  const trustBlocked = steps.some(step => /^(?:PermissionError: )?(?:Project trust is required for (?:attachment transfer|file access)|Dataset registration requires a trusted project on this service host)$/.test(toolError(step)));
  const attachmentUnreadable = steps.some(step => step.tool === "read_attachment"
    && toolError(step).includes("this file type has no text extractor"));
  const showTrust = trustBlocked && project.trusted === false;

  if (!showTrust && !attachmentUnreadable) return null;

  return (
    <div className="error-card tool-access-notice">
      {showTrust && (
        <>
          <strong>当前项目未授予信任</strong>
          <p>Agent 的项目文件操作已被拦截。你可以在「访问与执行」里确认是否信任此项目。</p>
          <button type="button" className="error-action-btn" onClick={() => openDetail({
            title: "编辑项目", kind: "project-settings", data: { project, openAccess: true },
          })}>
            打开项目设置
          </button>
        </>
      )}
      {attachmentUnreadable && (
        <p>这个附件无法按文本读取。请按实验类型准备并登记数据；如果是压缩包，先解包确认里面的文件格式。</p>
      )}
    </div>
  );
}
