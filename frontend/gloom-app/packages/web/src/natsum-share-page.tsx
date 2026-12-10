// Standalone public entry; original page/timeline, genuine first-party session.
import {createRoot} from "react-dom/client";
import {ConversationShareLandingLoader,ConversationShareLandingStatus} from "./share/ConversationShareLandingPage.js";
import {ConversationSharePreviewClient,parseConversationShareRoute,resolveConversationShareRouteLocale} from "./share/conversationSharePreviewClient.js";
import logo from "../../ui/src/assets/natsum-product-logo.svg?url";
import "./styles.css";

const root=createRoot(document.getElementById("root")!);
const code=parseConversationShareRoute(window.location.pathname);
const locale=resolveConversationShareRouteLocale(window.location.pathname);
document.documentElement.lang=locale;
document.title=locale==="zh-CN"?"Natsum 会话分享":"Natsum Conversation Share";
const product={name:"Natsum",brandMark:<><img src={logo} width={30} height={30} alt=""/><span>Natsum</span></>,
 importHref:code?"/natsum/?import-share="+encodeURIComponent(code):null,
 downloadHref:"/#overview",
 continueHelp:locale==="zh-CN"?"请登录 DeekSuck 并连接自己的 Natsum 设备后继续。":"Sign in to DeekSuck and connect your Natsum device to continue.",
 loginActions:<div className="flex flex-wrap gap-2"><a className="rounded-md bg-primary px-4 py-2 text-primary-foreground" href="/" target="_blank" rel="noopener noreferrer">{locale==="zh-CN"?"登录 DeekSuck":"Sign in to DeekSuck"}</a><button className="rounded-md border border-border px-4 py-2" onClick={()=>window.location.reload()}>{locale==="zh-CN"?"已登录，重新读取":"Signed in, reload"}</button></div>};
if(!code)root.render(<ConversationShareLandingStatus state={{kind:"error",error:"invalid_contract"}} locale={locale} product={product}/>);
else{
 let authenticated=false;
 try{const response=await fetch("/api/session",{credentials:"same-origin",redirect:"error"});if(response.ok)authenticated=(await response.json()).authenticated===true;}catch{/* The original preview request reports its own genuine availability/auth error. */}
 const client=new ConversationSharePreviewClient({baseUrl:window.location.origin+"/api/harness",fetchImpl:(input,init)=>fetch(input,{...init,credentials:"same-origin",redirect:"error"})});
 root.render(<ConversationShareLandingLoader shareCode={code} client={client} isAuthenticated={()=>authenticated} locale={locale} product={product}/>);
}
