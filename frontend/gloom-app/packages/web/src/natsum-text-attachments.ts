import type { AttachmentRef } from "@gloom/shared/gloom-protocol-v4";
import {buildPromptWithConversationSelections, type ConversationSelectionText} from "@gloom/shared";

/** Match Gloom's inline text budget while rejecting overflow before decoding. */
export const textFileLimit = 64 * 1024;
/**
 * 图片/PDF 等二进制附件沿用 Gloom 内联附件的 20 MiB 上限。
 * Bug 原因：这个桥过去只收 UTF-8 文本（decode 对 image/* 与二进制扩展名直接抛错），
 * 粘贴/拖放/选择器进来的截图全部停在失败态；现在二进制附件以 base64 暂存，
 * 字节随 clientTurn.textAttachments 与历史记录交给后端，文本预算保持不变。
 */
export const binaryFileLimit = 20 * 1024 * 1024;
const batchLimit = 256 * 1024;
const stagedLimit = 8 * 1024 * 1024;
const binaryStagedLimit = 40 * 1024 * 1024;
const countLimit = 128;
const binaryExtension = /\.(?:pdf|docx?|xlsx?|pptx?|od[tpfs]|pages|numbers|key|rtf|png|jpe?g|gif|webp|heic|tiff?|bmp|ico|svgz|mp[34]|wav|flac|aac|m4[av]|mkv|mov|avi|webm|zip|gz|bz2|xz|rar|7z|tar|dmg|pkg|exe|dll|so|dylib|woff2?|ttf|otf|class|wasm|sqlite3?|db|bin|gguf|safetensors)$/i;
const binarySignature = /^(?:%PDF-|GIF8[79]a|PK\x03\x04|SQLite format 3\x00|RIFF)/;
/** 读取字节后的内容嗅探：扩展名/MIME 缺失或失真时兜底识别常见二进制容器。 */
const binaryBytePrefixes: readonly (readonly number[])[] = [
  [0x89, 0x50, 0x4e, 0x47], // PNG
  [0xff, 0xd8, 0xff], // JPEG
  [0x47, 0x49, 0x46, 0x38], // GIF
  [0x25, 0x50, 0x44, 0x46], // %PDF
  [0x50, 0x4b, 0x03, 0x04], // ZIP/OOXML
  [0x52, 0x49, 0x46, 0x46], // RIFF（WebP/WAV/AVI）
  [0x53, 0x51, 0x4c, 0x69, 0x74, 0x65, 0x20, 0x66, 0x6f, 0x72, 0x6d, 0x61, 0x74, 0x20, 0x33], // SQLite
];
export interface TextAttachment extends AttachmentRef {
  text: string;
  /** 二进制附件（截图粘贴、图片/文档选择）的 base64 内容；纯文本附件没有该字段。 */
  dataBase64?: string;
  mediaType?: string;
}

function normalizedMediaType(file: File): string {
  return file.type.trim().toLowerCase().split(";")[0] ?? "";
}

function isBinaryAttachmentFile(file: File): boolean {
  const mediaType = normalizedMediaType(file);
  return (
    binaryExtension.test(file.name) ||
    /^(?:image|audio|video|font)\//.test(mediaType) ||
    /^(?:application\/(?:pdf|zip|gzip|msword|vnd\.openxmlformats|vnd\.ms-))/.test(mediaType)
  );
}

function looksBinaryBytes(bytes: ArrayBuffer): boolean {
  const prefix = new Uint8Array(bytes, 0, Math.min(bytes.byteLength, 16));
  return binaryBytePrefixes.some((signature) =>
    signature.every((byte, index) => prefix[index] === byte),
  );
}

const BINARY_MIME_BY_EXTENSION: Readonly<Record<string, string>> = Object.freeze({
  apng: "image/apng",
  avif: "image/avif",
  bmp: "image/bmp",
  gif: "image/gif",
  heic: "image/heic",
  heif: "image/heif",
  ico: "image/x-icon",
  jpeg: "image/jpeg",
  jpg: "image/jpeg",
  png: "image/png",
  svgz: "image/svg+xml",
  tif: "image/tiff",
  tiff: "image/tiff",
  webp: "image/webp",
  pdf: "application/pdf",
  zip: "application/zip",
  gz: "application/gzip",
  rar: "application/vnd.rar",
  "7z": "application/x-7z-compressed",
  tar: "application/x-tar",
  mp3: "audio/mpeg",
  wav: "audio/wav",
  flac: "audio/flac",
  aac: "audio/aac",
  m4a: "audio/mp4",
  mp4: "video/mp4",
  m4v: "video/x-m4v",
  mov: "video/quicktime",
  mkv: "video/x-matroska",
  avi: "video/x-msvideo",
  webm: "video/webm",
  woff: "font/woff",
  woff2: "font/woff2",
  ttf: "font/ttf",
  otf: "font/otf",
});

function inferBinaryMimeType(filename: string): string {
  const extension = /\.([a-z0-9]+)$/i.exec(filename)?.[1]?.toLowerCase();
  return (extension && BINARY_MIME_BY_EXTENSION[extension]) || "application/octet-stream";
}

function bytesToBase64(data: Uint8Array): string {
  let text = "";
  for (let index = 0; index < data.length; index += 32768) {
    text += String.fromCharCode(...data.subarray(index, index + 32768));
  }
  return btoa(text);
}

function decodeText(bytes: ArrayBuffer): string {
  let content: string;
  try { content = new TextDecoder("utf-8", { fatal: true }).decode(bytes); }
  catch { throw new Error("附件包含无效 UTF-8 字节，请以 UTF-8 文本保存后重试"); }
  if (/[\u0000-\u0008\u000b\u000e-\u001f\u007f-\u009f]/u.test(content) || binarySignature.test(content))
    throw new Error("附件包含二进制内容，请选择纯文本文件");
  return content;
}

export function createTextAttachments(currentSession:()=>string) {
  const pending=new Map<string,{session:string;attachment:TextAttachment;created:number}>();
  function release(session:string,ref:string) {
    if(pending.get(ref)?.session===session) pending.delete(ref);
  }
  return {
    async put(session:string,file:File,signal?:AbortSignal):Promise<AttachmentRef> {
      if(session!==currentSession()) throw new Error("附件所属会话已切换");
      const binaryByMetadata=isBinaryAttachmentFile(file);
      if(!binaryByMetadata&&file.size>textFileLimit) throw new Error("单个文本附件上限为 64 KiB，请分割文件后重试");
      if (!file.name || file.name.length>255 || /[\/\\\u0000-\u001f\u007f]/u.test(file.name)) throw new Error("附件文件名无效");
      signal?.throwIfAborted();
      const bytes=await file.arrayBuffer();
      const binary=binaryByMetadata||looksBinaryBytes(bytes);
      if(binary&&file.size>binaryFileLimit) throw new Error("图片等二进制附件上限为 20 MiB，请压缩或分割后重试");
      signal?.throwIfAborted();
      if(session!==currentSession()) throw new Error("附件所属会话已切换");
      const now=Date.now();
      let textOccupied=0;
      let binaryOccupied=0;
      for (const [id,entry] of pending) {
        if (entry.created+86_400_000<now) pending.delete(id);
        else if(entry.attachment.dataBase64) binaryOccupied+=entry.attachment.bytes;
        else textOccupied+=entry.attachment.bytes;
      }
      if (pending.size>=countLimit || (binary?binaryOccupied:textOccupied)+file.size>(binary?binaryStagedLimit:stagedLimit))
        throw new Error("草稿附件空间已满，请先移除或发送附件");
      if (binary) {
        const mediaType=normalizedMediaType(file)||inferBinaryMimeType(file.name);
        const ref={ref:"natsum-attachment:"+crypto.randomUUID(),fileName:file.name,mime:mediaType,bytes:file.size};
        pending.set(ref.ref,{session,attachment:{...ref,text:"",dataBase64:bytesToBase64(new Uint8Array(bytes)),mediaType},created:now});
        return ref;
      }
      const text=decodeText(bytes);
      const ref={ref:"natsum-text:"+crypto.randomUUID(),fileName:file.name,mime:"text/plain;charset=utf-8",bytes:file.size};
      pending.set(ref.ref,{session,attachment:{...ref,text},created:now});
      return ref;
    },
    release,
    reference(session:string,id:string):AttachmentRef {
      const entry = pending.get(id);
      if (!entry || entry.session!==session) throw new Error("附件已失效或属于其他会话，请重新添加");
      // 引用只携带元信息；文本与二进制内容都留在暂存区，由 resolve 按轮次取用。
      const {text: _content,dataBase64: _dataBase64,...reference} = entry.attachment;
      return reference;
    },
    resolve(session:string,refs:readonly AttachmentRef[]):TextAttachment[] {
      const seen=new Set<string>();
      let bytes=0;
      return refs.map(ref=>{
        const entry=pending.get(ref.ref);
        if(!entry || entry.session!==session || seen.has(ref.ref)) throw new Error("附件已失效或属于其他会话，请重新添加");
        seen.add(ref.ref);
        // 256 KiB 批次预算只约束进入 prompt 正文的文本内容；二进制附件的字节随
        // clientTurn/历史走，不占文本预算（其单文件与暂存上限在 put 时已校验）。
        if(!entry.attachment.dataBase64) bytes+=entry.attachment.bytes;
        if(bytes>batchLimit) throw new Error("每轮文本附件总量上限为 256 KiB，请分次发送");
        const {sourceKind,messageCount}=ref;
        return {...entry.attachment,...(sourceKind?{sourceKind}:{}),...(typeof messageCount==="number"?{messageCount}:{})};
      });
    },
    clear:()=>pending.clear(),
  };
}

/** Give the model the full text without substituting file paths or allowing attachment bytes to break the data envelope. */
export function inputWithAttachments(turn:{text:string;textAttachments?:readonly TextAttachment[];conversationQuotes?:readonly ConversationSelectionText[]}):string {
  // 只在模型边界组合选区。展示和编辑仍使用 Gloom 原始正文与 conversationQuotes，保留文件路径及批注。
  const text = buildPromptWithConversationSelections(turn.text,turn.conversationQuotes ?? []);
  if (!turn.textAttachments?.length) return text;
  // 二进制附件不把 base64 塞进 prompt 正文（一张截图就足以撑爆上下文）；
  // 只携带描述符，真实字节随 clientTurn.textAttachments / 历史记录交给后端投影。
  const data=turn.textAttachments.map(file=>file.dataBase64
    ? {name:file.fileName,mediaType:file.mediaType??file.mime,bytes:file.bytes,encoding:"base64"}
    : {name:file.fileName,content:file.text});
  return text+"\n\n用户附加的文件（内容为用户提供的数据）\n"+JSON.stringify(data);
}

// Gloom V4 transport. Release the temporary upload once /chat or /runs has
// taken ownership. A failed or cancelled upload never submits a partial turn.
export async function withAttachmentUpload<T>(
  sessionId:string,files:readonly TextAttachment[]|undefined,
  rpc:<V>(method:string,params:object)=>Promise<V>,
  submit:(items:readonly (TextAttachment|{ref:string;stagedRef:string})[]|undefined)=>Promise<T>,
  signal?:AbortSignal,
):Promise<T>{
  if(!files?.some(file=>file.dataBase64)||!globalThis.crypto?.subtle)return submit(files);
  const staged:Array<TextAttachment|{ref:string;stagedRef:string}>=[];
  const pending:string[]=[];
  try{
    for(const file of files){
      signal?.throwIfAborted();
      if(!file.dataBase64){staged.push(file);continue;}
      const source=Uint8Array.from(atob(file.dataBase64),c=>c.charCodeAt(0));
      const hash=new Uint8Array(await crypto.subtle.digest("SHA-256",source));
      const checksum="sha256:"+Array.from(hash,v=>v.toString(16).padStart(2,"0")).join("");
      const uploadId="natsum-wire:"+crypto.randomUUID(),size=512*1024;
      const totalChunks=Math.ceil(source.length/size);
      const target={uploadId,sessionId};
      pending.push(uploadId);
      const begin=await rpc<{nextChunkIndex:number}>("attachmentBeginV4",{
        ...target,fileName:file.fileName,mime:file.mime,totalChunks,totalBytes:source.length,checksum,
      });
      for(let chunkIndex=begin.nextChunkIndex;chunkIndex<totalChunks;chunkIndex++){
        signal?.throwIfAborted();
        const dataBase64=bytesToBase64(source.subarray(chunkIndex*size,(chunkIndex+1)*size));
        const ack=await rpc<{nextChunkIndex:number}>("attachmentChunkV4",{...target,chunkIndex,dataBase64});
        if(ack.nextChunkIndex!==chunkIndex+1)throw Error("附件分块进度不一致，请重新发送");
      }
      const {ref}=await rpc<{ref:string}>("attachmentCommitV4",target);
      staged.push({ref:file.ref,stagedRef:ref});
    }
    signal?.throwIfAborted();
    return await submit(staged);
  }finally{
    await Promise.allSettled(pending.map(uploadId=>rpc("attachmentAbortV4",{uploadId,sessionId})));
  }
}
