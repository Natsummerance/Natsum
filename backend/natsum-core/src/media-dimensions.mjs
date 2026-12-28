// Layout hints only. Never decode media, follow references or pass header data to the page.
import {extname} from 'node:path';

function size(width, height, swap=false) {
 if (![width,height].every(n=>Number.isInteger(n)&&n>0&&n<=131072)) return;
 return swap?{width:height,height:width}:{width,height};
}

async function jpegSize(read) {
 let b=await read(0,256),offset=0;
 if (b.readUInt16BE(0)!==0xffd8) return;
 let rotated=false, i=2;
 // Skip APP payloads (including embedded thumbnails) using their segment lengths.
 for (let markers=0;markers<64;markers++) {
  if (i+32>b.length) {
   offset+=i;
   b=await read(offset,256);
   i=0;
  }
  if (b[i]!==0xff) break;
  if (b[i+1]===0xff) {i++;continue;}
  const tag=b[i+1], length=b.readUInt16BE(i+2);
  if (length<2||tag===0xda||tag===0xd9) break;
  if (tag===0xe1&&b.toString('latin1',i+4,i+10)==='Exif\0\0') {
   const t=b.subarray(i+10,i+2+length), little=t.toString('latin1',0,2)==='II';
   const short=p=>little?t.readUInt16LE(p):t.readUInt16BE(p);
   const dir=little?t.readUInt32LE(4):t.readUInt32BE(4);
   const end=dir+2>t.length?0:Math.min(t.length,dir+2+12*short(dir));
   for (let p=dir+2;p+12<=end;p+=12) {
    if (short(p)===0x112) rotated=short(p+8)>=5&&short(p+8)<=8;
   }
  }
  if (tag>=0xc0&&tag<=0xcf&&![0xc4,0xc8,0xcc].includes(tag)&&length>=7)
   return size(b.readUInt16BE(i+7),b.readUInt16BE(i+5),rotated);
  i+=2+length;
 }
}

// ISO-BMFF track headers carry the displayed size and rotation. Skip the mdat payload
// by its declared length even when moov comes last. Reject broken or cyclic lengths.
async function trackSize(read) {
 let budget=32;
 async function scan(offset,end,depth) {
  while (budget-- > 0 && offset+8<=end) {
   const header=await read(offset,16);
   if (header.length<8) return;
   const code=header.toString('latin1',4,8);
   const extended=header.readUInt32BE(0)===1;
   const length=extended?Number(header.readBigUInt64BE(8)):header.readUInt32BE(0);
   const start=offset+(extended?16:8), next=offset+length;
   if (!Number.isSafeInteger(next)||next>end||next<start) return;
   if ((depth===0&&code==='moov')||(depth===1&&code==='trak')) {
    const result=await scan(start,next,depth+1);
    if (result) return result;
   } else if (depth===2&&code==='tkhd') {
    if (next-start<84) return;
    const b=await read(start,Math.min(96,next-start));
    const p=b[0]===1?88:76;
    if (b.length<p+8) return;
    return size(Math.round(b.readUInt32BE(p)/65536),Math.round(b.readUInt32BE(p+4)/65536),
      b.readInt32BE(p-36)===0&&b.readInt32BE(p-20)===0&&b.readInt32BE(p-32)!==0);
   }
   offset=next;
  }
 }
 return scan(0,Number.MAX_SAFE_INTEGER,0);
}

const headerLengths=new Map(Object.entries({
 png:24,apng:24,gif:10,bmp:26,ico:8,webp:30,svg:512,avif:512,webm:1024,
}));

export async function previewDimensions(files,path) {
 const ext=extname(path).slice(1).toLowerCase();
 let bytesLeft=2048;
 const read=async (offset,length)=>{
  if (length<=0||length>bytesLeft) return Buffer.alloc(0);
  bytesLeft-=length;
  return Buffer.from(await files.readFileRange({path,offset,length}));
 };
 if (ext==='jpg'||ext==='jpeg') return jpegSize(read);
 if (['mp4','m4v','mov'].includes(ext)) return trackSize(read);
 const length=headerLengths.get(ext);
 if (!length) return;
 const b=await read(0,length);
 const tag=(start,n=4)=>b.toString('latin1',start,start+n);
 if ((ext==='png'||ext==='apng')&&tag(0,8)==='\x89PNG\r\n\x1a\n'&&tag(12)==='IHDR')
  return size(b.readUInt32BE(16),b.readUInt32BE(20));
 if (ext==='gif'&&['GIF87a','GIF89a'].includes(tag(0,6))) return size(b.readUInt16LE(6),b.readUInt16LE(8));
 if (ext==='bmp'&&tag(0,2)==='BM') return size(b.readInt32LE(18),Math.abs(b.readInt32LE(22)));
 if (ext==='ico'&&b.length===8&&b.readUInt32LE(0)===65536) return size(b[6]||256,b[7]||256);
 if (ext==='webp'&&tag(0)==='RIFF'&&tag(8)==='WEBP') {
  if (tag(12)==='VP8X') return size(b.readUIntLE(24,3)+1,b.readUIntLE(27,3)+1);
  if (tag(12)==='VP8 ') return size(b.readUInt16LE(26)&0x3fff,b.readUInt16LE(28)&0x3fff);
  if (tag(12)==='VP8L'&&b[20]===47) {
   const bits=b.readUInt32LE(21);
   return size((bits&0x3fff)+1,((bits>>>14)&0x3fff)+1);
  }
 }
 if (ext==='svg') {
  const svg=/<svg\b[^>]*>/i.exec(b.toString('utf8'))?.[0];
  const w=svg?.match(/\swidth\s*=\s*["']([\d.]+)(?:px)?["']/i);
  const h=svg?.match(/\sheight\s*=\s*["']([\d.]+)(?:px)?["']/i);
  const box=svg?.match(/\sviewBox\s*=\s*["']([^"']+)["']/i)?.[1].trim().split(/[\s,]+/);
  return size(Math.round(w&&h?w[1]:box?.[2]),Math.round(w&&h?h[1]:box?.[3]));
 }
 if (ext==='avif'&&tag(4)==='ftyp') {
  const p=b.indexOf('ispe');
  if (p>=4) return size(b.readUInt32BE(p+8),b.readUInt32BE(p+12));
 }
 if (ext==='webm'&&b.readUInt32BE(0)===0x1a45dfa3) {
  // PixelWidth and PixelHeight are small EBML unsigned integers in the video track.
  const tracks=b.indexOf(Buffer.from([0x16,0x54,0xae,0x6b]));
  if (tracks<0) return;
  const data=b.toString('latin1',tracks);
  const field=pattern=>{
   const m=pattern.exec(data);
   return m&&b.readUIntBE(tracks+m.index+2,m[1].charCodeAt(0)&0x7f);
  };
  return size(field(/\xb0([\x81-\x84])/),field(/\xba([\x81-\x84])/));
 }
}
