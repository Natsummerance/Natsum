/**
 * 粘贴板文件采集（composer 附件共享工具）。
 *
 * Bug 原因：macOS 上截图、跨应用复制的图片经常只出现在 clipboardData.items——
 * WebKit（WKWebView/Safari，Natsum 桌面壳）与部分 Chromium 剪贴板源不会填充
 * DataTransfer.files，文件只能逐项从 kind==="file" 的条目 getAsFile() 取回。
 * 只读 files 的实现会让「粘贴图片」静默落空：files 为空、文本也为空时
 * handlePaste 直接 return，附件 chip 不出现，而拖放与 + 菜单却正常，
 * 形成「只有粘贴坏掉」的观感（用户报障：输入框内无法粘贴图片）。
 *
 * 采集规则：files 非空时原样使用（Chromium 会同时填充 files 与 items，
 * 二者取一即可，避免同一文件被计数两次）；files 为空时才逐项读取 items。
 * 附件管线本身不做 MIME 白名单过滤，这里也不按类型筛选，图片/视频/文档一视同仁。
 */

/**
 * 剪贴板图片的 File.name 可能为空（WebKit 截图/图片粘贴常给空名或无名条目），
 * 而附件 chip、暂存落盘与发送引用都依赖文件名；按 MIME 补一个可读的兜底名。
 */
const FALLBACK_EXTENSION_BY_MIME: Readonly<Record<string, string>> = Object.freeze({
  "image/apng": "apng",
  "image/avif": "avif",
  "image/bmp": "bmp",
  "image/gif": "gif",
  "image/heic": "heic",
  "image/heif": "heif",
  "image/jpeg": "jpg",
  "image/jpg": "jpg",
  "image/png": "png",
  "image/svg+xml": "svg",
  "image/tiff": "tiff",
  "image/webp": "webp",
  "image/x-icon": "ico",
});

function fallbackFilenameForFile(file: File): string {
  const mimeType = (file.type.split(";", 1)[0] ?? "").trim().toLowerCase();
  const extension = FALLBACK_EXTENSION_BY_MIME[mimeType] ?? "dat";
  return `pasted-attachment-${Date.now()}.${extension}`;
}

function withFallbackFilename(file: File): File {
  if (file.name.trim().length > 0) return file;
  // File 构造接受 Blob 部件；这里只借名与类型，字节由底层 Blob 持有。
  return new File([file], fallbackFilenameForFile(file), { type: file.type });
}

/**
 * 从 paste 事件的 clipboardData 采集文件：优先 files，为空时回退 items（kind==="file"）。
 * 无名文件补兜底文件名；其余保持原样，交给附件管线按 MIME/扩展名处理。
 */
export function collectClipboardPasteFiles(clipboardData: DataTransfer): File[] {
  const files = Array.from(clipboardData.files);
  if (files.length > 0) return files.map(withFallbackFilename);
  const items = clipboardData.items;
  if (!items || typeof items.length !== "number") return files;
  const collected: File[] = [];
  for (let index = 0; index < items.length; index += 1) {
    // DataTransferItemList 是索引访问器（规范没有 item() 方法），越界读为 undefined。
    const item = items[index];
    if (!item || item.kind !== "file") continue;
    const file = typeof item.getAsFile === "function" ? item.getAsFile() : null;
    if (file) collected.push(withFallbackFilename(file));
  }
  return collected;
}