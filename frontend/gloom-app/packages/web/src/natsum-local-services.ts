import {localValue} from "./natsum-chat.js";
import type {Root} from "@gloom/ui";
import type {createPreferences} from "./natsum-preferences.js";
type Services=Parameters<typeof Root>[0]["services"];

export function localAccountServices(preferences:ReturnType<typeof createPreferences>) {
  const unsupported=async()=>{throw Error("请使用设置 › 账号管理中的 Deeksuck 套餐页面");};
  // Coding Plan monitor 系方法的空快照日期：按调用端本地自然日回推，形状对齐 @gloom/shared。
  const dayKey=(offset:number)=>new Date(Date.now()+offset*86400000).toISOString().slice(0,10);
  const emptyCodingPlanUsage=(params:{range?:string;customStartDate?:string|null;customEndDate?:string|null}={})=>{
    const range=params.range==="today"||params.range==="30d"||params.range==="custom"?params.range:"7d";
    const start=range==="custom"?(params.customStartDate?.trim()||dayKey(-6))
      :range==="30d"?dayKey(-29):range==="today"?dayKey(0):dayKey(-6);
    const end=range==="custom"?(params.customEndDate?.trim()||dayKey(0)):dayKey(0);
    const detail={cacheHitRate:null,cacheHitRateTrend:null,totalCredits:0,totalCreditsTrend:null,averageDailyCredits:0,averageDailyCreditsTrend:null};
    return {range,rangeStartDate:start,rangeEndDate:end,generatedAt:Date.now(),
      sourceProvider:{id:"deeksuck",name:"Deeksuck"},quota:null,
      activity:{summary:{totalTokens:0,peakDailyTokens:0,peakDailyTokensDate:null,totalUsageDurationMs:0,currentStreakDays:0,longestStreakDays:0,favoriteModelName:null},
        heatmap:{startDate:null,endDate:null,maxTokens:0,weeks:[]}},
      detail:{model:{...detail},tool:{...detail}},
      modelUsage:{xTime:[],granularity:"day" as const,totalModelCallCount:0,totalTokensUsage:0,modelDataList:[],modelSummaryList:[]},
      toolUsage:{xTime:[],granularity:"day" as const,toolDataList:[],toolSummaryList:[]},
      health:{xTime:[],proMaxDecodeSpeed:[],liteDecodeSpeed:[]}};
  };
  const usageStatsService=new Proxy({
    // 应用用量：聚合 natsum.sqlite history_turns 的真实 usage（agent-db 口径，与 getSnapshot 同源）。
    getAppUsageSnapshot:(params:object)=>localValue("history",{op:"appUsage",...params}),
    // 使用统计 getSnapshot：history op usageSnapshot 按 workspace 聚合 history_turns，
    // 返回 UsageStatsSnapshot（按日补齐、按模型/工具聚合）。dataSource/accountAccess 等
    // monitor 系字段本机没有对应数据源，只透传 range/timeZone；range 非法时回落 7d。
    getSnapshot:(params:{range?:string;timeZone?:string}={})=>localValue("history",{op:"usageSnapshot",
      range:params.range==="all"||params.range==="30d"?params.range:"7d",
      ...(params.timeZone?{timeZone:params.timeZone}:{})}),
    // Natsum 没有 Gloom/GloomCn Coding Plan 账号：monitor 系方法返回面板可直接渲染的
    // 空快照/空结果，不 throw 破坏面板；形状以 @gloom/shared 契约与消费方读取字段为准。
    getCodingPlanUsageSnapshot:(params:{range?:string;customStartDate?:string|null;customEndDate?:string|null}={})=>Promise.resolve(emptyCodingPlanUsage(params)),
    getCodingPlanCredits:async()=>({generatedAt:Date.now(),balance:null,purchase:null}),
    getCodingPlanRegularTps:async()=>undefined,
    getCodingPlanResetStatus:async()=>({availableFiveHourResets:[],availableWeekResets:[],latestFiveHourResetHistory:null,latestWeekResetHistory:null,hasUnreadHistory:false}),
    requestCodingPlanResetOpportunity:async()=>({granted:false,nextTryAt:null}),
    useCodingPlanReset:async()=>({used:true}),
    markCodingPlanResetHistoryRead:async()=>{},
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