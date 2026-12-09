import {localValue} from "./natsum-chat.js";
import type {Root} from "@gloom/ui";
import type {createPreferences} from "./natsum-preferences.js";
type Services=Parameters<typeof Root>[0]["services"];

export function localAccountServices(preferences:ReturnType<typeof createPreferences>) {
  const unsupported=async()=>{throw Error("请使用设置内的本机 Deeksuck 套餐与充值页面");};
  const usageStatsService=new Proxy({
    getAppUsageSnapshot:(params:object)=>localValue("history",{op:"appUsage",...params}),
    getEntitlementSnapshot:async()=>{
      const overview=await localValue<{source?:string}>("site",{path:"/api/overview",method:"GET"});
      const authenticated=overview.source!=="local";
      return {generatedAt:Date.now(),authenticated,unavailableReason:"no_plan",
        provider:authenticated?{id:"deeksuck",name:"Deeksuck"}:null,remaining:null,subscription:null,quota:null};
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
  return {usageStatsService,codingPlanSubscriptionService,clientScenesService:{list:async()=>({code:0,msg:"OK",data:[]})}};
}

