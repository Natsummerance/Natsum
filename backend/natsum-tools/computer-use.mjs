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

// Use the main display's live pixel mode. The Finder desktop bounds combine
// monitors and can silently aim a click at the wrong app on a Retina display.
const DISPLAY_CACHE={at:0,value:null};
export async function mainDisplay(){
 if(DISPLAY_CACHE.value&&Date.now()-DISPLAY_CACHE.at<1000)return DISPLAY_CACHE.value;
 const out=await jxa(`ObjC.import('CoreGraphics');
  const id=$.CGMainDisplayID(),b=$.CGDisplayBounds(id),m=$.CGDisplayCopyDisplayMode(id);
  JSON.stringify({width:b.size.width,height:b.size.height,originX:b.origin.x,originY:b.origin.y,
    scale:Number($.CGDisplayModeGetPixelWidth(m))/Number($.CGDisplayModeGetWidth(m))});`);
 const value=JSON.parse(out);
 if(![value.width,value.height,value.scale].every(n=>Number.isFinite(n)&&n>0))throw Error('无法读取显示器尺寸');
 DISPLAY_CACHE.at=Date.now();DISPLAY_CACHE.value=value;
 return value;
}

export async function computerScreenshot(){
 const dir=await fs.mkdtemp(join(tmpdir(),'natsum-screen-'));
 const file=join(dir,'main.png');
 try{
  await run('/usr/sbin/screencapture',['-x','-D','1','-t','png',file]);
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
  await fs.rm(dir,{recursive:true,force:true});
 }
}

// 截图像素 → CGEvent 全局点（除以缩放倍数并平移到主屏全局原点）。
const coordinate=async(x,y)=>{
 const display=await mainDisplay();
 if(!(x>=0&&y>=0&&x<display.width*display.scale&&y<display.height*display.scale))
  throw Error('坐标超出截图范围');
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

// ── Accessibility（AX）元素层 ──
// 真正的 computer use：直连 macOS 辅助功能 API 读取元素树并按元素操作
// （AXPress / AXSetValue），截图像素坐标循环降级为兜底。授权口径与上面一致：
// 调用进程链继承 Natsum.app 的「辅助功能」授权。JXA 在 System Events 的
// record/point 取值上不稳定，这里改用 AppleScript 输出制表行、node 解析。
const AX_AS_BASE=`
on clean(s)
 set o to ""
 repeat with ch in (characters of s)
  set c to ch as text
  if c is tab or c is linefeed or c is return then
   set o to o & " "
  else
   set o to o & c
  end if
 end repeat
 return o
end clean
on walk(el, depth, out, maxN)
  tell application "System Events"
 if (count of out) ≥ maxN then return out
 if depth > 12 then return out
 set roleName to ""
 try
  set roleName to my clean((role of el) as text)
 on error
  return out
 end try
 set ttl to ""
 try
  set ttl to my clean((title of el) as text)
 end try
 set dsc to ""
 try
  set dsc to my clean((description of el) as text)
 end try
 set val to ""
 try
  if (subrole of el as text) is not "AXSecureTextField" then
   set rawText to (value of el) as text
   if (length of rawText) > 120 then set rawText to text 1 thru 120 of rawText
   set val to my clean(rawText)
  end if
 end try
 set posX to 0
 set posY to 0
 set szW to 0
 set szH to 0
 try
  set p to position of el
  set posX to item 1 of p as integer
  set posY to item 2 of p as integer
  set s to size of el
  set szW to item 1 of s as integer
  set szH to item 2 of s as integer
 end try
 set acts to ""
 try
  repeat with a in (actions of el)
   if acts is not "" then set acts to acts & ","
   set acts to acts & (a as text)
  end repeat
 end try
 set end of out to roleName & tab & ttl & tab & dsc & tab & val & tab & posX & tab & posY & tab & szW & tab & szH & tab & acts
 try
  repeat with k in (UI elements of el)
   set out to my walk(k, depth + 1, out, maxN)
  end repeat
 end try
 return out
  end tell
end walk
on collect(el, depth, flat, maxN)
  tell application "System Events"
 if (count of flat) ≥ maxN then return flat
 if depth > 12 then return flat
 try
  set roleName to (role of el) as text
  set end of flat to el
 on error
  return flat
 end try
 try
  repeat with k in (UI elements of el)
   set flat to my collect(k, depth + 1, flat, maxN)
  end repeat
 end try
 return flat
  end tell
end collect
on findProcess(appName)
 tell application "System Events"
  if appName is "" then
   return first process whose frontmost is true
  else
   return first process whose name is appName
  end if
 end tell
end findProcess
`;

const AX_WALK_AS=(app)=>AX_AS_BASE+`
on run argv
 set appName to item 1 of argv
 set proc to my findProcess(appName)
 set out to {}
 tell application "System Events"
  repeat with w in (windows of proc)
   set out to my walk(w, 0, out, 400)
  end repeat
 end tell
 set acc to ""
 repeat with row in out
  if acc is not "" then set acc to acc & linefeed
  set acc to acc & row
 end repeat
 return acc
end run
`;

const AX_ACT_AS=(app)=>AX_AS_BASE+`
on run argv
 set appName to item 1 of argv
 set targetId to (item 2 of argv) as integer
 set actionName to item 3 of argv
 set setValue to item 4 of argv
 set proc to my findProcess(appName)
 set flat to {}
 tell application "System Events"
  repeat with w in (windows of proc)
   set flat to my collect(w, 0, flat, 400)
  end repeat
 end tell
 if (count of flat) ≤ targetId then return "ERR element-not-found count=" & (count of flat)
 set el to item (targetId + 1) of flat
 if actionName is "set" then
  try
   tell application "System Events" to set value of el to setValue
   return "OK AXSetValue"
  on error e
   return "ERR " & e
  end try
 end if
 try
  tell application "System Events" to perform action "AXPress" of el
  return "OK AXPress"
 end try
 try
  set p to position of el
  set s to size of el
  set cx to (item 1 of p) + ((item 1 of s) / 2)
  set cy to (item 2 of p) + ((item 2 of s) / 2)
  return "CLICK " & (cx as integer) & " " & (cy as integer)
 on error e
  return "ERR " & e
 end try
end run
`;

export async function computerElements({app}={}){
 const raw=await run('/usr/bin/osascript',['-e',AX_WALK_AS(String(app??'')),'--',String(app??'')]);
 const rows=String(raw).split('\n').filter(row=>row.trim());
 const elements=rows.map((row,index)=>{
  const [role,title,desc,value,x,y,w,h,actions]=row.split('\t');
  return {i:index,role:role??'',title:title??'',desc:desc??'',value:value??'',
   x:Number(x)||0,y:Number(y)||0,w:Number(w)||0,h:Number(h)||0,
   actions:(actions||'').split(',').filter(Boolean)};
 });
 if(!elements.length)throw Error('AX 元素树为空：目标应用可能没有窗口或无辅助功能授权。');
 return {app:String(app??'frontmost'),elements,at:new Date().toISOString(),
  note:'i 为元素索引，供 computer_click_element / computer_set_value 使用；坐标为全局点坐标。'};
}

/** 全局点坐标点击（AX 元素中心兜底；不做截图像素换算）。 */
export async function computerClickPoints({x,y}={}){
 const pointX=Number(x),pointY=Number(y);
 if(!Number.isFinite(pointX)||!Number.isFinite(pointY))throw Error('坐标无效。');
 await jxa(`ObjC.import('CoreGraphics');
  const point=$.CGPointMake(${pointX},${pointY});
  $.CGEventPost($.kCGHIDEventTap,$.CGEventCreateMouseEvent(null,1,point,0));
  $.CGEventPost($.kCGHIDEventTap,$.CGEventCreateMouseEvent(null,2,point,0));
  'clicked';`);
 return {x:pointX,y:pointY,at:new Date().toISOString()};
}

export async function computerAct({id,action='press',value='',app}={}){
 const index=Number(id);
 if(!Number.isSafeInteger(index)||index<0)throw Error('computer_act 需要非负整数 id（来自 computer_elements）。');
 const raw=await run('/usr/bin/osascript',['-e',AX_ACT_AS(String(app??'')),'--',
  String(app??''),String(index),String(action),String(value??'')]);
 const text=String(raw).trim();
 if(text.startsWith('ERR'))throw Error('AX 操作失败：'+text.slice(4));
 if(text.startsWith('CLICK ')){
  const [,cx,cy]=text.split(' ');
  const result=await computerClickPoints({x:cx,y:cy});
  return {id:index,action,via:'CGEvent-center',...result};
 }
 return {id:index,action,via:text.replace('OK ',''),at:new Date().toISOString()};
}
export async function computerDrag({x,y,toX,toY}){
 const a=await coordinate(x,y),b=await coordinate(toX,toY);
 await jxa(`ObjC.import("CoreGraphics");
  function post(type,x,y){$.CGEventPost($.kCGHIDEventTap,$.CGEventCreateMouseEvent(null,type,$.CGPointMake(x,y),0))}
  const a=${JSON.stringify(a)},b=${JSON.stringify(b)};
  post(1,a.pointX,a.pointY);
  try{for(let i=1;i<=18;i++){post(6,a.pointX+(b.pointX-a.pointX)*i/18,a.pointY+(b.pointY-a.pointY)*i/18);delay(.015)}}finally{post(2,b.pointX,b.pointY)};`);
 return {ok:true};
}
