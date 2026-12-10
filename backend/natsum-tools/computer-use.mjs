// macOS Computer Use 原语：语义参照 anthropic-quickstarts/computer-use-demo（MIT），
// 实现只用系统自带组件——screencapture 截屏、osascript(JXA)+CGEvent 点击/滚动、
// System Events 键入——不引入第三方二进制。调用进程需要继承「辅助功能」授权
// （Natsum.app 已授权时子进程链自动可用）。
import {execFile} from 'node:child_process';
import {promises as fs} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';

const run=(program,args)=>new Promise((resolve,reject)=>{
 execFile(program,args,{maxBuffer:32*1024*1024,timeout:30000},(error,stdout,stderr)=>{
  if(error)reject(Object.assign(error,{stderr:String(stderr||'').slice(0,400)}));else resolve(stdout);
 });
});
const jxa=script=>run('/usr/bin/osascript',['-l','JavaScript','-e',script]);

// PNG 头部 IHDR 读取像素尺寸（纯字节解析，不引图像库）。
function pngSize(buffer){
 if(buffer.length<24||buffer.readUInt32BE(0)!==0x89504e47)return null;
 return {width:buffer.readUInt32BE(16),height:buffer.readUInt32BE(20)};
}

// 主屏点尺寸缓存。JXA 的 ObjC 类方法（NSScreen）在本机 osascript 上不可用，
// 改用 Finder 桌面窗口边界（点坐标，含主屏全局原点）；缩放倍数由截屏像素推导。
const DISPLAY_CACHE={at:0,value:null};
async function mainDisplay(){
 if(DISPLAY_CACHE.value&&Date.now()-DISPLAY_CACHE.at<60000)return DISPLAY_CACHE.value;
 let value={width:0,height:0,originX:0,originY:0,scale:1};
 try{
  const out=await run('/usr/bin/osascript',['-e','tell application "Finder" to get bounds of window of desktop']);
  const parts=String(out).trim().split(',').map(Number);
  if(parts.length===4&&parts.every(Number.isFinite))
   value={width:parts[2]-parts[0],height:parts[3]-parts[1],originX:parts[0],originY:parts[1],scale:1};
 }catch{}
 DISPLAY_CACHE.at=Date.now();DISPLAY_CACHE.value=value;
 return value;
}

export async function computerScreenshot(){
 const file=join(tmpdir(),`natsum-cua-${Date.now()}-${process.pid}.png`);
 try{
  // -x 静默（无快门音）；不带 -D 时捕获主屏，与点坐标映射一致。
  await run('/usr/sbin/screencapture',['-x','-t','png',file]);
  const buffer=await fs.readFile(file);
  const size=pngSize(buffer);
  const display=await mainDisplay();
  // 截图像素 ÷ Finder 点尺寸 = 真实缩放倍数（Retina 为 2）。
  const scale=display.width>0&&size?size.width/display.width:1;
  DISPLAY_CACHE.value={...display,scale};
  return {base64:buffer.toString('base64'),mediaType:'image/png',bytes:buffer.length,
   pixelSize:size,points:{width:display.width,height:display.height},scale,
   note:'主屏截屏；click 坐标使用截图像素，内部自动按缩放换算回全局点坐标。'};
 }finally{
  await fs.unlink(file).catch(()=>{});
 }
}

// 截图像素 → CGEvent 全局点（除以缩放倍数并平移到主屏全局原点）。
const coordinate=async(x,y)=>{
 const display=await mainDisplay();
 const pointX=Number(x)/display.scale+display.originX;
 const pointY=Number(y)/display.scale+display.originY;
 if(!Number.isFinite(pointX)||!Number.isFinite(pointY))throw Error('坐标无效：需要屏幕像素数字。');
 return {pointX,pointY};
};

const MOUSE_BUTTONS={left:0,right:1,middle:2};
const MOUSE_DOWN={left:1,right:4,middle:3};
const MOUSE_UP={left:2,right:5,middle:4};

export async function computerClick({x,y,button='left',clickCount=1}={}){
 const {pointX,pointY}=await coordinate(x,y);
 const times=Math.max(1,Math.min(4,Math.trunc(clickCount)||1));
 const mouse=MOUSE_BUTTONS[button]??0;
 await jxa(`ObjC.import('CoreGraphics');
  const point=$.CGPointMake(${pointX},${pointY});
  for(let i=0;i<${times};i++){
   const down=$.CGEventCreateMouseEvent(null,${MOUSE_DOWN[button]??1},point,${mouse});
   $.CGEventPost($.kCGHIDEventTap,down);
   const up=$.CGEventCreateMouseEvent(null,${MOUSE_UP[button]??2},point,${mouse});
   $.CGEventPost($.kCGHIDEventTap,up);
  }
  'clicked';`);
 return {x:Number(x),y:Number(y),button,clickCount:times,at:new Date().toISOString()};
}

export async function computerMove({x,y}={}){
 const {pointX,pointY}=await coordinate(x,y);
 await jxa(`ObjC.import('CoreGraphics');
  const event=$.CGEventCreateMouseEvent(null,$.kCGEventMouseMoved,$.CGPointMake(${pointX},${pointY}),0);
  $.CGEventPost($.kCGHIDEventTap,event);
  'moved';`);
 return {x:Number(x),y:Number(y),at:new Date().toISOString()};
}

export async function computerScroll({x,y,direction='down',amount=3}={}){
 const bounded=Math.max(1,Math.min(10,Math.trunc(amount)||3));
 const {pointX,pointY}=await coordinate(x??0,y??0);
 // wheel1=垂直（下为正），wheel2=水平（右为正）；滚动前移动指针到目标窗口。
 const script=`ObjC.import('CoreGraphics');
  const move=$.CGEventCreateMouseEvent(null,$.kCGEventMouseMoved,$.CGPointMake(${pointX},${pointY}),0);
  $.CGEventPost($.kCGHIDEventTap,move);
  const vertical=${direction==='up'?-bounded:direction==='down'?bounded:0};
  const horizontal=${direction==='left'?-bounded:direction==='right'?bounded:0};
  const event=$.CGEventCreateScrollWheelEvent(null,$.kCGScrollEventUnitLine,2,vertical,horizontal);
  $.CGEventPost($.kCGHIDEventTap,event);
  'scrolled';`;
 await jxa(script);
 return {direction,amount:bounded,at:new Date().toISOString()};
}
export async function computerType({text}={}){
 const value=String(text??'');
 if(!value)throw Error('computer_type 需要非空 text。');
 // JXA run(argv) 接收参数，execFile 数组参数天然处理引号与 Unicode。
 await run('/usr/bin/osascript',['-l','JavaScript','-e',
  `function run(argv){const s=Application('System Events');s.keystroke(argv[0]);}`,
  '--',value]);
 return {characters:value.length,at:new Date().toISOString()};
}

// System Events 键名 → 虚拟键码（US 布局）。
const KEY_CODES={
 return:36,tab:48,escape:53,delete:51,backspace:51,enter:36,space:49,
 left:123,right:124,up:126,down:125,home:115,end:119,pageup:116,pagedown:121,
 a:0,b:11,c:8,d:2,e:14,f:3,g:5,h:4,i:34,j:38,k:40,l:37,m:46,n:45,o:31,p:35,
 q:12,r:15,s:1,t:17,u:32,v:9,w:13,x:7,y:16,z:6,
};
// 组合键修饰符 → JXA keyDown 符号名。
const MODIFIERS={command:'command',cmd:'command',control:'control',ctrl:'control',option:'option',alt:'option',shift:'shift',fn:'fn',function:'fn'};

export async function computerKey({key}={}){
 const name=String(key??'').trim().toLowerCase();
 if(!name)throw Error('computer_key 需要 key。');
 const parts=name.split('+').map(part=>part.trim());
 const base=parts[parts.length-1];
 const modifiers=parts.slice(0,-1);
 let statement;
 if(modifiers.length){
  if(!(base in KEY_CODES))throw Error('组合键的末键无效：'+name);
  const downs=modifiers.map(modifier=>{
   const symbol=MODIFIERS[modifier];
   if(!symbol)throw Error('未知修饰键：'+modifier+'；支持 command/ctrl/alt/shift。');
   return `systemEvents.keyDown('${symbol}');`;
  });
  const ups=[...modifiers].reverse().map(modifier=>`systemEvents.keyUp('${MODIFIERS[modifier]}');`);
  statement=[...downs,`systemEvents.keyCode(${KEY_CODES[base]});`,...ups].join('');
 }else if(base in KEY_CODES){
  statement=`systemEvents.keyCode(${KEY_CODES[base]});`;
 }else if(base.length===1){
  statement=`systemEvents.keystroke(${JSON.stringify(base)});`;
 }else{
  throw Error('未知按键：'+name+'；支持 return/tab/escape/delete/backspace/space/方向键/home/end/pageup/pagedown、单字母及 cmd+字母 等组合。');
 }
 await jxa(`function run(){
  const systemEvents=Application('System Events');
  ${statement}
 }`);
 return {key:name,at:new Date().toISOString()};
}
