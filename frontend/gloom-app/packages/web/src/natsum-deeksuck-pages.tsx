import {useCallback,useContext,useEffect,useRef,useState} from "react";
import {NatsumIntegration} from "../../ui/src/NatsumIntegration.js";
import {Tabs,TabsContent,TabsList,TabsTrigger} from "../../ui/src/components/ui/tabs.js";
import {AppUsagePanel} from "../../ui/src/settings/usage-stats/AppUsagePanel.js";
import {Button} from "../../ui/src/components/ui/button.js";
import {overviewPage,usagePage} from "../../../../deeksuck/modules/pages.js";
import {rechargePage} from "../../../../deeksuck/modules/recharge.js";
import originalStyles from "../../../../deeksuck/styles.css?inline";
import controlStyles from "../../../../deeksuck/deepseek-controls.css?inline";
import {setPortalRoot} from "../../../../deeksuck/modules/ui.js";
type Page="overview"|"usage"|"billing";
function DeeksuckPage({page,onNavigate,authenticated}:{page:Page;onNavigate:(page:Page)=>void;authenticated:boolean}) {
  const host=useRef<HTMLDivElement>(null);
  useEffect(()=>{
    const controller=new AbortController();
    const root=host.current!.shadowRoot ?? host.current!.attachShadow({mode:"open"});
    const style=document.createElement("style");
    style.textContent=originalStyles.replaceAll(":root",":host")+controlStyles+
      ":host{display:block;color:var(--color-foreground);--bg:var(--color-background);--panel:var(--color-surface);--text:var(--color-foreground);--muted:var(--color-muted-foreground);--border:var(--color-border);--card:var(--color-background);--surface:var(--color-background);--line:var(--color-border);--input-line:var(--color-border)}";
    const body=document.createElement("div");body.className="page-content";
    root.replaceChildren(style,body);setPortalRoot(root);
    const context={signal:controller.signal,user:null,navigate:(value:string)=>{if(["overview","usage","billing"].includes(value))onNavigate(value as Page);}};
    const render={overview:overviewPage,usage:usagePage,billing:rechargePage}[page];
    if(authenticated)body.append(render(context));
    else {const notice=document.createElement("p");notice.setAttribute("role","status");notice.textContent="请先登录 DeekSuck，再查看网站套餐、余额和用量。";body.append(notice);}
    return ()=>{controller.abort();setPortalRoot(null);root.replaceChildren();};
  },[page,onNavigate,authenticated]);
  return <div ref={host}/>;
}
export function LocalUsagePages() {
  const account=useContext(NatsumIntegration);
  const [tab,setTab]=useState(()=>sessionStorage.getItem("natsum:usage-tab") || "app");
  useEffect(()=>{
    sessionStorage.removeItem("natsum:usage-tab");
    const open=()=>{sessionStorage.removeItem("natsum:usage-tab");setTab("billing");};
    window.addEventListener("natsum:billing-open",open);
    return ()=>window.removeEventListener("natsum:billing-open",open);
  },[]);
  const navigate=useCallback((page:Page)=>setTab(page),[]);
  return <Tabs value={tab} onValueChange={setTab}>
    <TabsList><TabsTrigger value="app">应用用量</TabsTrigger><TabsTrigger value="usage">Deeksuck 用量</TabsTrigger>
      <TabsTrigger value="overview">余额</TabsTrigger><TabsTrigger value="billing">套餐与充值</TabsTrigger></TabsList>
    <TabsContent value="app"><AppUsagePanel/></TabsContent>
    {(["usage","overview","billing"] as const).map(page=><TabsContent key={page} value={page}>
      <Button variant="ghost" size="sm" onClick={()=>window.dispatchEvent(new Event("natsum:open-account"))}>关联 Deeksuck 账号</Button>
      <DeeksuckPage page={page} onNavigate={navigate} authenticated={!!account?.username}/>
    </TabsContent>)}
  </Tabs>;
}

