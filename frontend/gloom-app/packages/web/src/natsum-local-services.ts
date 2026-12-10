import {localValue} from "./natsum-chat.js";
import type {Root} from "@gloom/ui";
import type {createPreferences} from "./natsum-preferences.js";
type Services=Parameters<typeof Root>[0]["services"];

export function localAccountServices(preferences:ReturnType<typeof createPreferences>) {
  const unsupported=async()=>{throw Error("请使用设置 › 账号管理中的 Deeksuck 套餐页面");};
  const usageStatsService=new Proxy({
    getAppUsageSnapshot:(params:object)=>localValue("history",{op:"appUsage",...params}),
    getEntitlementSnapshot:async()=>{
      const overview=await localValue<{source?:string;credits:{balance:number|null}}>("site",{path:"/api/overview",method:"GET"});
      const authenticated=overview.source!=="local";
      if(!authenticated)return {generatedAt:Date.now(),authenticated:false,unavailableReason:"not_authenticated",provider:null,remaining:null,subscription:null,quota:null};
      const recharge=await localValue<{tier:string;tier_label:string;orders:{plan:string;status:string;credited_at:string|null;created_at:string}[]}>("site",{path:"/api/recharge",method:"GET"});
      const purchased=recharge.orders.find(order=>order.plan===recharge.tier&&order.status==="credited");
      // 网站积分不等于原 Gloom 的“剩余请求次数”，保留网站真实单位。
      return {generatedAt:Date.now(),authenticated:true,
        provider:{id:"deeksuck",name:"Deeksuck"},context:{scope:"personal",displayName:recharge.tier_label,productId:recharge.tier},
        remaining:null,quota:null,deeksuckBalance:overview.credits.balance,
        subscription:{identityType:"unknown",identityMasked:null,details:[{productId:recharge.tier,productName:recharge.tier_label,purchaseTime:purchased?.credited_at??null,beginTime:purchased?.credited_at??null,expireTime:null}]}};
    },
  },{get(target,key){return Reflect.get(target,key) ?? unsupported;}}) as unknown as Services["usageStatsService"];
  const codingPlanSubscriptionService=new Proxy({
    getStaticProducts:async()=>({}),
    getStaticTeamProducts:async()=>({}),
    getStartPlanPreview:async()=>null,
    getManualClaimPlanPreviews:async()=>({plans:[]}),
    getForceUpdateConfig:async()=>null,
    getRequestVerificationConfig:async()=>null,
    getBillingDiscount:async()=>undefined,
    getModelContextBudgetStrategy:async()=>"preflight-v1",
    getDynamicWorkflowClientConfig:async()=>{
      const chosen=preferences.adapter.getSnapshot().values["gloom.dynamicWorkflowMode"];
      const mode=["disabled","onDemand","alwaysOn"].includes(String(chosen)) ? chosen : "onDemand";
      return {mode,enabled:mode!=="disabled",offeredMode:"onDemand",source:"override"};
    },
    getOffPeakClientConfig:async()=>({enabled:false,modelSelectionView:{revision:0,providers:[],selection:null}}),
  },{get(target,key){return Reflect.get(target,key) ?? unsupported;}}) as unknown as Services["codingPlanSubscriptionService"];
  return {usageStatsService,codingPlanSubscriptionService};
}

