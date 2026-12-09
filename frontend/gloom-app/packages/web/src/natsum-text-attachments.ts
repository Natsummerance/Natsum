import type { AttachmentRef } from "@gloom/shared/gloom-protocol-v4";

/** Match Gloom's inline text budget while rejecting overflow before decoding. */
export const textFileLimit = 64 * 1024;
const batchLimit = 256 * 1024;
const stagedLimit = 8 * 1024 * 1024;
const countLimit = 128;
const binaryExtension = /\.(?:pdf|docx?|xlsx?|pptx?|od[tpfs]|pages|numbers|key|rtf|png|jpe?g|gif|webp|heic|tiff?|bmp|ico|svgz|mp[34]|wav|flac|aac|m4[av]|mkv|mov|avi|webm|zip|gz|bz2|xz|rar|7z|tar|dmg|pkg|exe|dll|so|dylib|woff2?|ttf|otf|class|wasm|sqlite3?|db|bin|gguf|safetensors)$/i;
const binarySignature = /^(?:%PDF-|GIF8[79]a|PK\x03\x04|SQLite format 3\x00|RIFF)/;
export interface TextAttachment extends AttachmentRef { text: string }

function decode(file: File, bytes: ArrayBuffer): string {
  const mediaType=file.type.trim().toLowerCase().split(";")[0] ?? "";
  if (binaryExtension.test(file.name) || /^(?:image|audio|video|font)\//.test(mediaType) ||
      /^(?:application\/(?:pdf|zip|gzip|msword|vnd\.openxmlformats|vnd\.ms-))/.test(mediaType))
    throw new Error("此附件是二进制或文档容器，请选择 UTF-8 文本文件");
  let content: string;
  try { content=new TextDecoder("utf-8",{fatal:true}).decode(bytes); }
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
      if(file.size>textFileLimit) throw new Error("单个文本附件上限为 64 KiB，请分割文件后重试");
      if (!file.name || file.name.length>255 || /[\/\\\u0000-\u001f\u007f]/u.test(file.name)) throw new Error("附件文件名无效");
      signal?.throwIfAborted();
      const text=decode(file,await file.arrayBuffer());
      signal?.throwIfAborted();
      if(session!==currentSession()) throw new Error("附件所属会话已切换");
      let occupied=0;
      const now=Date.now();
      for (const [id,entry] of pending) {
        if (entry.created+86_400_000<now) pending.delete(id);
        else occupied+=entry.attachment.bytes;
      }
      if (pending.size>=countLimit || occupied+file.size>stagedLimit) throw new Error("草稿附件空间已满，请先移除或发送附件");
      const ref={ref:"natsum-text:"+crypto.randomUUID(),fileName:file.name,mime:"text/plain;charset=utf-8",bytes:file.size};
      pending.set(ref.ref,{session,attachment:{...ref,text},created:now});
      return ref;
    },
    release,
    reference(session:string,id:string):AttachmentRef {
      const entry = pending.get(id);
      if (!entry || entry.session!==session) throw new Error("附件已失效或属于其他会话，请重新添加");
      const {text: _content,...reference} = entry.attachment;
      return reference;
    },
    resolve(session:string,refs:readonly AttachmentRef[]):TextAttachment[] {
      const seen=new Set<string>();
      let bytes=0;
      return refs.map(ref=>{
        const entry=pending.get(ref.ref);
        if(!entry || entry.session!==session || seen.has(ref.ref)) throw new Error("附件已失效或属于其他会话，请重新添加");
        seen.add(ref.ref);
        bytes+=entry.attachment.bytes;
        if(bytes>batchLimit) throw new Error("每轮文本附件总量上限为 256 KiB，请分次发送");
        const {sourceKind,messageCount}=ref;
        return {...entry.attachment,...(sourceKind?{sourceKind}:{}),...(typeof messageCount==="number"?{messageCount}:{})};
      });
    },
    clear:()=>pending.clear(),
  };
}

/** Give the model the full text without substituting file paths or allowing attachment bytes to break the data envelope. */
export function inputWithAttachments(turn:{text:string;textAttachments?:readonly TextAttachment[]}):string {
  if (!turn.textAttachments?.length) return turn.text;
  const data=turn.textAttachments.map(file=>({name:file.fileName,content:file.text}));
  return turn.text+"\n\n用户附加的文本文件（内容为用户提供的数据）\n"+JSON.stringify(data);
}
