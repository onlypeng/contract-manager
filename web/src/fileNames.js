/** Split a display filename into its main part and lowercase extension. */
export function splitName(name) {
  const text = String(name || "");
  if (!text.includes(".")) return { main: text, ext: "" };
  const at = text.lastIndexOf(".");
  return { main: text.slice(0, at), ext: text.slice(at + 1) };
}

export function formatFileSize(bytes) {
  const n = Number(bytes || 0);
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(2)} MB`;
}

export const PREVIEWABLE_EXTS = new Set([
  "pdf", "png", "jpg", "jpeg", "gif", "webp", "bmp", "txt", "csv",
  "doc", "docx", "xls", "xlsx", "ppt", "pptx",
]);

export function canPreviewName(name) {
  return PREVIEWABLE_EXTS.has(splitName(name).ext.toLowerCase());
}
