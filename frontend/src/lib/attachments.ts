import { ApiError, type Json } from "./api.ts";

export async function uploadAttachment(sessionId: string, file: File, options: {
  onProgress?: (percent: number) => void;
  signal?: AbortSignal;
} = {}): Promise<Json> {
  const limit = /\.(npy|npz|mat|h5|hdf5)$/i.test(file.name) ? 512 : /\.(png|jpe?g|webp|gif)$/i.test(file.name) ? 5 : 20;
  if (file.size > limit * 1024 * 1024) throw new Error(`${file.name} 超过 ${limit} MiB 上传上限`);
  return new Promise((resolve, reject) => {
    const request = new XMLHttpRequest();
    const abort = () => request.abort();
    request.open("POST", `/api/sessions/${encodeURIComponent(sessionId)}/attachments`);
    request.setRequestHeader("Content-Type", "application/octet-stream");
    request.setRequestHeader("X-Research-Client", "desktop");
    request.setRequestHeader("X-Attachment-Name", encodeURIComponent(file.name));
    request.upload.onprogress = (event) => {
      if (event.lengthComputable) options.onProgress?.(Math.round(100 * event.loaded / event.total));
    };
    request.onload = () => {
      try {
        const value = JSON.parse(request.responseText);
        if (request.status >= 200 && request.status < 300) resolve(value);
        else reject(new ApiError(request.status, value));
      } catch { reject(new Error(`上传回执读取失败（HTTP ${request.status}）`)); }
    };
    request.onerror = () => reject(new Error("上传连接中断。重新连接工作台后可找回已保存的附件。"));
    request.onabort = () => reject(new DOMException("上传已取消", "AbortError"));
    request.onloadend = () => options.signal?.removeEventListener("abort", abort);
    if (options.signal?.aborted) { reject(new DOMException("上传已取消", "AbortError")); return; }
    options.signal?.addEventListener("abort", abort, { once: true });
    request.send(file);
  });
}

export function originalAttachmentUrl(sessionId: string, attachmentId: string) {
  return `/api/sessions/${encodeURIComponent(sessionId)}/attachments/${encodeURIComponent(attachmentId)}/original`;
}

export function previewAttachmentUrl(sessionId: string, attachmentId: string) {
  return `/api/sessions/${encodeURIComponent(sessionId)}/attachments/${encodeURIComponent(attachmentId)}/preview`;
}

export function imageAttachmentError(attachments: Json[], vision: unknown): string {
  const images = attachments.filter((item) => item.kind === "image");
  if (images.length > 4) return "每条消息最多发送 4 张图片，请移除多余图片。";
  if (images.some((item) => item.bytes > 5 * 1024 * 1024)) return "图片输入上限为 5 MiB，请移除或缩小超限图片。原文件已保留。";
  if (images.length && vision !== true) return "当前模型的图片能力未确认。请选择支持图片的模型，或移除图片附件。";
  return "";
}

export function clipboardImages(data: DataTransfer): File[] {
  const files = Array.from(data.items ?? []).filter((item) => item.kind === "file")
    .map((item) => item.getAsFile()).filter((file): file is File => file !== null);
  return (files.length ? files : Array.from(data.files ?? []))
    .filter((file) => /^(image\/(png|jpeg|webp|gif))$/i.test(file.type));
}

export function selectedAttachments(text: string): Json[] {
  const marker = "\nSelected attachments (source data):\n";
  const index = text.lastIndexOf(marker);
  if (index < 0) return [];
  try {
    const value = JSON.parse(text.slice(index + marker.length));
    return Array.isArray(value) ? value.filter((item) => typeof item?.attachment_id === "string") : [];
  } catch {
    return [];
  }
}
