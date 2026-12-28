// One action on stdin, no listening sockets, desktop tokens or arguments.
import {createHash} from 'node:crypto';
import * as mac from './computer-use.mjs';

async function snapshot(app){
 const tree=await mac.computerElements({app});
 for(const row of tree.elements){
  const {title,role,x,y,w,h}=row;
  row._state=createHash('sha256').update(JSON.stringify([app,role,title,x,y,w,h])).digest('hex');
 }
 return tree;
}

async function execute(name,args){
 switch(name){
  case 'computer_screenshot': {
   const {base64,pixelSize,scale}=await mac.computerScreenshot();
   return {image:base64,pixelSize,scale};
  }
  case 'computer_elements':return snapshot(args.app);
  case 'computer_click_element':
  case 'computer_set_value':{
   const row=(await snapshot(args.app)).elements[args.id];
   if(!row||row._state!==args.expected)throw Error('目标已变化，请重新读取控件');
   return mac.computerAct({...args,action:name==='computer_click_element'?'press':'set'});
  }
  case 'computer_drag':return mac.computerDrag(args);
  case 'computer_click':return mac.computerClick(args);
  case 'computer_move':return mac.computerMove(args);
  case 'computer_scroll':return mac.computerScroll(args);
  case 'computer_key':return mac.computerKey(args);
  case 'computer_type':return mac.computerType(args);
  default:throw Error('电脑操作无效');
 }
}
try{
 let data='';
 process.stdin.setEncoding('utf8');
 for await(const part of process.stdin){data+=part;if(data.length>1024*1024)throw Error('参数过长')}
 const call=JSON.parse(data);
 process.stdout.write(JSON.stringify(await execute(call.name,call.arguments)));
}catch(error){
 process.stdout.write(JSON.stringify({error:error.code?'请检查辅助功能或屏幕录制权限':error.message.slice(0,140)}));
}
