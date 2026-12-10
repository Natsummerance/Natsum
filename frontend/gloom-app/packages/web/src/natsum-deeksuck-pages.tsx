// 使用统计（设置 › 使用统计）宿主侧实现。
// - 应用用量：原生 AppUsagePanel 原样复用，页面本身不改。
// - Deeksuck 用量：deeksuck 站点用量页嵌入 shadow DOM；注入原生视觉覆盖，
//   让指标卡、面板、图表跟随当前应用主题 token（此前跟随系统深浅色，暗色应用下偏色）。
// - 余额与套餐已移到设置「账号管理」分栏（AccountSettingsSection）；充值入口在此转发。
// - 顶部切换复用原生 usage-stats 药丸样式（USAGE_STATS_TABS_*_CLASS），并收紧与页头标题的间距。
import {useCallback,useContext,useEffect,useRef,useState} from "react";
import {NatsumIntegration} from "../../ui/src/NatsumIntegration.js";
import {Tabs,TabsContent,TabsList,TabsTrigger} from "../../ui/src/components/ui/tabs.js";
import {AppUsagePanel} from "../../ui/src/settings/usage-stats/AppUsagePanel.js";
import {
  USAGE_STATS_TABS_LIST_CLASS,
  USAGE_STATS_TABS_TRIGGER_CLASS,
} from "../../ui/src/settings/usage-stats/usageStatsUiParts.js";
import {Button} from "../../ui/src/components/ui/button.js";
import {setPendingSettingsSectionIntent} from "../../ui/src/lib/settingsNavigation.js";
import {usagePage} from "../../../../deeksuck/modules/pages.js";
import originalStyles from "../../../../deeksuck/styles.css?inline";
import controlStyles from "../../../../deeksuck/deepseek-controls.css?inline";
import {setPortalRoot} from "../../../../deeksuck/modules/ui.js";

// shadow DOM 根变量映射：deeksuck 站点 token → Gloom 设计 token。
// 卡片/浮层用 surface 填充（此前映射到 background，指标卡与页面同色看不见）。
const hostVariables=":host{display:block;color:var(--color-foreground);--bg:var(--color-background);"+
  "--panel:var(--color-surface);--text:var(--color-foreground);--muted:var(--color-muted-foreground);"+
  "--border:var(--color-border);--card:var(--color-surface);--surface:var(--color-input);"+
  "--line:var(--color-border);--input-line:var(--color-border);--hover:var(--color-surface-hover);"+
  "--active:var(--color-selected);--blue:var(--color-brand);--blue-soft:var(--color-accent);"+
  "--primary-bg:var(--color-primary);--primary-text:var(--color-primary-foreground)}";
// 原生视觉覆盖：用量页页头让位设置页页头；余额条移入「账号管理」；
// 指标卡/面板/表格圆角与留白对齐原生 usage-stats；ds-ref 图表变量改跟应用主题。
const nativeOverrides=".usage-page{--card:var(--color-surface);--text:var(--color-foreground);"+
  "--muted:var(--color-muted-foreground);--ds-ref-card:var(--color-surface);--ds-ref-layer:var(--color-surface);"+
  "--ds-ref-text:var(--color-foreground);--ds-ref-secondary:var(--color-muted-foreground);"+
  "--ds-ref-tertiary:var(--color-muted-foreground);--ds-ref-caption:var(--color-muted-foreground);"+
  "--ds-ref-hover:var(--color-surface-hover);--ds-ref-border:var(--color-border);"+
  "--ds-ref-border-inverted:var(--color-border);--ds-ref-brand:var(--color-foreground)}"+
  ".usage-page .page-heading{display:none}"+
  ".usage-page .usage-account-balances{display:none}"+
  ".usage-page .metric{min-height:0;padding:14px 16px;gap:6px;border-radius:12px;background:var(--color-surface)}"+
  ".usage-page .metric-label{font-size:12px}"+
  ".usage-page .metric-value{font-size:22px}"+
  ".usage-page .metric-value small{font-size:11px}"+
  ".usage-page .usage-toolbar{margin:4px 0 12px}"+
  ".usage-page .usage-result{margin-top:4px}"+
  ".usage-page .panel{border-radius:12px}"+
  ".usage-page .panel-heading{padding:14px 16px 10px}"+
  ".usage-page .panel-body,.usage-page .panel-pad{padding:0 16px 16px}"+
  ".usage-page th,.usage-page td{padding:10px 16px}";

type Page="app"|"usage";

function DeeksuckUsagePage({onNavigate,authenticated}:{onNavigate:(page:string)=>void;authenticated:boolean}) {
  const host=useRef<HTMLDivElement>(null);
  useEffect(()=>{
    const controller=new AbortController();
    const root=host.current!.shadowRoot ?? host.current!.attachShadow({mode:"open"});
    const style=document.createElement("style");
    style.textContent=originalStyles.replaceAll(":root",":host")+controlStyles+hostVariables+nativeOverrides;
    const body=document.createElement("div");body.className="page-content";
    root.replaceChildren(style,body);setPortalRoot(root);
    const context={signal:controller.signal,user:null,navigate:onNavigate};
    if(authenticated)body.append(usagePage(context));
    else {const notice=document.createElement("p");notice.setAttribute("role","status");notice.textContent="请先登录 Deeksuck，再查看网站用量。";body.append(notice);}
    return ()=>{controller.abort();setPortalRoot(null);root.replaceChildren();};
  },[onNavigate,authenticated]);
  return <div ref={host}/>;
}

// 余额/套餐不再由使用统计承载：充值入口转发到设置「账号管理」分栏并预选套餐页。
function openAccountSection() {
  sessionStorage.setItem("natsum:account-tab","billing");
  setPendingSettingsSectionIntent("account");
}

export function LocalUsagePages() {
  const account=useContext(NatsumIntegration);
  const [tab,setTab]=useState<Page>(()=>{
    const stored=sessionStorage.getItem("natsum:usage-tab");
    sessionStorage.removeItem("natsum:usage-tab");
    // 旧充值入口意图（natsum:usage-tab=billing）改落账号管理分栏。
    if(stored==="billing")queueMicrotask(openAccountSection);
    return stored==="usage"?"usage":"app";
  });
  useEffect(()=>{
    const open=()=>openAccountSection();
    window.addEventListener("natsum:billing-open",open);
    return ()=>window.removeEventListener("natsum:billing-open",open);
  },[]);
  const navigate=useCallback((page:string)=>{
    if(page==="usage")setTab("usage");
    else openAccountSection();
  },[]);
  return <Tabs value={tab} onValueChange={value=>setTab(value as Page)}>
    <TabsList className={USAGE_STATS_TABS_LIST_CLASS}>
      <TabsTrigger value="app" className={USAGE_STATS_TABS_TRIGGER_CLASS}>应用用量</TabsTrigger>
      <TabsTrigger value="usage" className={USAGE_STATS_TABS_TRIGGER_CLASS}>Deeksuck 用量</TabsTrigger>
    </TabsList>
    <TabsContent value="app"><AppUsagePanel/></TabsContent>
    <TabsContent value="usage">
      {!account?.username&&<Button variant="outline" size="sm" className="mb-2" data-testid="natsum-usage-login"
        onClick={()=>window.dispatchEvent(new Event("natsum:open-account"))}>登录 Deeksuck</Button>}
      <DeeksuckUsagePage onNavigate={navigate} authenticated={!!account?.username}/>
    </TabsContent>
  </Tabs>;
}