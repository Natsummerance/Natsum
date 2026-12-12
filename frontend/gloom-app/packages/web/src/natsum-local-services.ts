import {localValue} from "./natsum-chat.js";
import type {Root} from "@gloom/ui";
import type {createPreferences} from "./natsum-preferences.js";
type Services=Parameters<typeof Root>[0]["services"];

type SiteUsage = {
  source?:string;truncated?:boolean;
  items:{created_at:string;model:string;credits:number;input_tokens:number;output_tokens:number}[];
};
const day=86400000;
async function siteUsage(params:{range?:string;customStartDate?:string|null;customEndDate?:string|null;timeZone?:string}={}) {
  const range=params.range==="today"||params.range==="30d"||params.range==="custom"?params.range:"7d";
  const zone=params.timeZone||Intl.DateTimeFormat().resolvedOptions().timeZone;
  const clock=new Intl.DateTimeFormat("sv-SE",{timeZone:zone,year:"numeric",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",second:"2-digit",hourCycle:"h23"});
  const local=(ms:number)=>clock.format(ms).replace(" ","T");
  const today=Date.parse(local(Date.now()).slice(0,10)+"T00:00:00Z");
  const stamp=(key:string|null|undefined)=>Date.parse((key??"")+"T00:00:00Z");
  const start=range==="custom"?stamp(params.customStartDate):today-(range==="today"?0:range==="30d"?29:6)*day;
  const end=range==="custom"?stamp(params.customEndDate):today;
  const days=(end-start)/day+1;
  if(!Number.isInteger(days)||days<1||days>30||end>today)throw Error("请选择不超过 30 天的用量区间");
  const midnight=(ms:number)=>{
    let value=ms;
    for(let i=0;i<3;i++)value+=ms-Date.parse(local(value)+"Z");
    return value/1000;
  };
  const query=new URLSearchParams({start_timestamp:String(midnight(start)),end_timestamp:String(midnight(end+day)),
    timezone:String(start/1000-midnight(start)),group_by:"model"});
  const site=await localValue<SiteUsage>("site",{method:"GET",path:"/api/usage?"+query});
  if(site.source==="local")throw Error("请先登录 DeekSuck");
  if(!Array.isArray(site.items))throw Error("网站用量数据不完整");
  if(site.truncated)throw Error("网站记录超过单次返回上限，请缩短查询范围");
  const dates=Array.from({length:days},(_,i)=>new Date(start+i*day).toISOString().slice(0,10));
  const hourly=days===1;
  const xTime=hourly?Array.from({length:24},(_,i)=>String(i).padStart(2,"0")+":00"):dates;
  const daily=dates.map(date=>({date,totalTokens:0,turnCount:0,toolCallCount:0}));
  const zero=()=>xTime.map(()=>0);
  const modelUsage=new Map<string,{modelName:string;tokensUsage:number[];creditsUsage:number[];outputTokensUsage:number[];totalTokens:number;totalCredits:number}>();
  let totalCredits=0,totalTokens=0;
  for(const row of site.items){
    const date=local(Date.parse(row.created_at)), index=dates.indexOf(date.slice(0,10)), cell=daily[index];
    const bucket=hourly?Number(date.slice(11,13)):index;
    if(!cell)continue;
    const name=row.model||"未标记模型";
    const model=modelUsage.get(name)??{modelName:name,tokensUsage:zero(),creditsUsage:zero(),outputTokensUsage:zero(),totalTokens:0,totalCredits:0};
    const tokens=row.input_tokens+row.output_tokens;
    cell.totalTokens+=tokens;cell.turnCount++;
    model.tokensUsage[bucket]=(model.tokensUsage[bucket]??0)+tokens;
    model.creditsUsage[bucket]=(model.creditsUsage[bucket]??0)+row.credits;
    model.outputTokensUsage[bucket]=(model.outputTokensUsage[bucket]??0)+row.output_tokens;
    model.totalTokens+=tokens;model.totalCredits+=row.credits;modelUsage.set(name,model);
    totalTokens+=tokens;totalCredits+=row.credits;
  }
  const modelDataList=[...modelUsage.values()].sort((a,b)=>b.totalTokens-a.totalTokens).map((model,sortOrder)=>({...model,sortOrder}));
  const modelSummaryList=modelDataList.map(({modelName,totalTokens,totalCredits,sortOrder})=>({modelName,totalTokens,totalCredits,sortOrder}));
  const peak=daily.reduce((a,b)=>a.totalTokens>=b.totalTokens?a:b);
  const weeks:{weekIndex:number;days:unknown[]}[]=[];
  let currentStreakDays=0,longestStreakDays=0;
  daily.forEach((cell,i)=>{
    const offset=i+new Date(start).getUTCDay(), weekIndex=Math.floor(offset/7);
    const week=weeks[weekIndex]??={weekIndex,days:Array(7).fill(null)};
    week.days[offset%7]={...cell,level:cell.totalTokens?Math.ceil(cell.totalTokens*4/peak.totalTokens):0};
    currentStreakDays=cell.turnCount?currentStreakDays+1:0;
    longestStreakDays=Math.max(longestStreakDays,currentStreakDays);
  });
  const detail={cacheHitRate:null,cacheHitRateTrend:null,totalCreditsTrend:null,averageDailyCreditsTrend:null};
  const granularity=hourly?"hour":"day";
  return {range,rangeStartDate:dates[0],rangeEndDate:dates.at(-1),generatedAt:Date.now(),quota:null,
    sourceProvider:{id:"deeksuck",name:"DeekSuck"},
    activity:{summary:{totalTokens,peakDailyTokens:peak.totalTokens,peakDailyTokensDate:peak.totalTokens?peak.date:null,
      totalUsageDurationMs:0,currentStreakDays,longestStreakDays,favoriteModelName:modelDataList[0]?.modelName??null},
      heatmap:{startDate:dates[0],endDate:dates.at(-1),maxTokens:peak.totalTokens,weeks}},
    detail:{model:{...detail,totalCredits,averageDailyCredits:totalCredits/days},tool:{...detail,totalCredits:0,averageDailyCredits:0}},
    modelUsage:{xTime,granularity,totalModelCallCount:site.items.length,totalTokensUsage:totalTokens,modelDataList,modelSummaryList},
    toolUsage:{xTime:[],granularity,toolDataList:[],toolSummaryList:[]},health:{xTime:[],proMaxDecodeSpeed:[],liteDecodeSpeed:[]}};
}

type Plan={id:string;name:string;amount_fen:number;credits:number;storage_gib:number;persona_limit:number|null};
type Order={id:string;order_code:string;plan:string;status:string;week_start:string;amount_fen:number;credits:number;name:string;created_at:number;credited_at:string|null};
type Catalog={enabled:boolean;tier:string;tier_label:string;week_start:string;plans:Plan[];orders:Order[]};
const recharge=async()=>{
  const value=await localValue<Catalog>("site",{method:"GET",path:"/api/recharge"});
  if(!Array.isArray(value?.plans)||!Array.isArray(value.orders))throw Error("网站未返回有效的套餐和订单");
  return value;
};
function product(catalog:Catalog,productId:string){
  const plan=catalog.plans.find(p=>p.id===productId);
  if(!plan)throw Error("该套餐已下架，请刷新");
  const order=catalog.orders.find(o=>o.week_start===catalog.week_start);
  const available=catalog.enabled&&!order;
  const equity=[plan.credits+" 积分",plan.storage_gib+" GiB 存储",plan.persona_limit===null?"角色不限":plan.persona_limit+" 个角色"];
  // 网站采用一次性微信订单。保留金额原值，不能把周购买限制折算成包月订阅。
  return {...plan,productId,productName:plan.name,displayOrder:catalog.plans.indexOf(plan),priceCurrency:"CNY",
    priceUnit:"once",equity,productEquityList:equity.map(productEquityTitle=>({productEquityTitle})),
    originalAmount:plan.amount_fen/100,payAmount:plan.amount_fen/100,salePrice:plan.amount_fen/100,
    canPurchase:available,isAllowBuy:available,isEnable:catalog.enabled,buyLimit:1,userAllowBuyNum:available?1:0,
    renew:false,bizId:order?.plan===productId?order.id:productId,inCurrentPeriod:catalog.tier===productId};
}
async function payment(bizId:string){
  const catalog=await recharge();
  const order=catalog.orders.find(o=>o.id===bizId||o.order_code===bizId||(o.plan===bizId&&o.week_start===catalog.week_start));
  if(!order)throw Error("当前账号没有此订单");
  return order;
}
async function checkout(planId:string){
  const catalog=await recharge();
  const plan=product(catalog,planId);
  if(!catalog.enabled)throw Error("网站尚未开放充值");
  const existing=catalog.orders.find(o=>o.week_start===catalog.week_start);
  if(existing){
    if(existing.plan!==planId)throw Error("本周已有订单，请先查看该订单");
    return existing;
  }
  return localValue<Order>("site",{path:"/api/recharge/orders",method:"POST",body:{plan:plan.productId}});
}
const agreement=(order:Order)=>{
  if(order.status!=="pending")throw Error("订单已提交，刷新后可查看到账状态");
  return {orderId:order.id,signType:"WECHAT",sign:"/api/recharge/orders/"+encodeURIComponent(order.id)+"/qr"};
};
export const siteBilling={
  catalog:recharge,checkout,
  async submit(orderId:string,transaction_ref:string){
    return localValue<Order>("site",{path:"/api/recharge/orders/"+encodeURIComponent(orderId)+"/submit",
      method:"POST",body:{transaction_ref}});
  },
};
export function localAccountServices(preferences:ReturnType<typeof createPreferences>,models:Services["modelSelectionService"]) {
  const usageStatsService={
    // 应用用量：聚合 natsum.sqlite history_turns 的真实 usage（agent-db 口径，与 getSnapshot 同源）。
    getAppUsageSnapshot:(params:object)=>localValue("history",{op:"appUsage",...params}),
    // 使用统计 getSnapshot：history op usageSnapshot 按 workspace 聚合 history_turns，
    // 返回 UsageStatsSnapshot（按日补齐、按模型/工具聚合）。dataSource/accountAccess 等
    // monitor 系字段本机没有对应数据源，只透传 range/timeZone；range 非法时回落 7d。
    getSnapshot:(params:{range?:string;timeZone?:string}={})=>localValue("history",{op:"usageSnapshot",
      range:params.range==="all"||params.range==="30d"?params.range:"7d",
      ...(params.timeZone?{timeZone:params.timeZone}:{})}),
    getCodingPlanUsageSnapshot:siteUsage,
    getCodingPlanCredits:async()=>{
      const site=await localValue<{source?:string;credits:{balance:number|null;total_spent:number|null}}>("site",{method:"GET",path:"/api/overview"});
      // 网站积分没有 Gloom 加速包的过期时间或百分比，保留原单位。
      return {generatedAt:Date.now(),balance:null,purchase:null,deeksuckBalance:site.credits.balance,spent:site.credits.total_spent};
    },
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
  } as unknown as Services["usageStatsService"];
  const codingPlanSubscriptionService={
    getStaticProducts:async()=>{
      const catalog=await recharge();
      return {deeksuck:catalog.plans.map(plan=>product(catalog,plan.id))};
    },
    batchPreview:async()=>{
      const catalog=await recharge();
      return {isSubscribed:false,isAuthenticated:true,productList:catalog.plans.map(p=>product(catalog,p.id))};
    },
    productInfo:async({productId}:{productId:string})=>product(await recharge(),productId),
    preview:async({productId}:{productId:string})=>product(await recharge(),productId),
    createSign:async({bizId,payType,renew}:{bizId:string;payType?:string;renew?:boolean})=>{
      if(renew||(payType&&payType!=="WECHAT"))throw Error("DeekSuck 仅支持微信一次性充值");
      const catalog=await recharge();
      return agreement(catalog.plans.some(p=>p.id===bizId)?await checkout(bizId):await payment(bizId));
    },
    updateSign:async({bizId,payType}:{bizId:string;payType?:string})=>
      {
        if(payType&&payType!=="WECHAT")throw Error("DeekSuck 仅支持微信一次性充值");
        return agreement(await payment(bizId));
      },
    checkPendingOrders:async()=>{
      const catalog=await recharge();
      const orders=catalog.orders.filter(o=>o.status==="submitted"||o.status==="settling"||
        (o.status==="pending"&&o.week_start===catalog.week_start));
      return {hasPendingOrders:orders.length>0,orders};
    },
    checkPayment:async({bizId}:{bizId:string})=>{
      const order=await payment(bizId);
      return {status:order.status,orderId:order.id,credited:order.status==="credited"};
    },
    getModelContextBudgetStrategy:async()=>"preflight-v1",
    getDynamicWorkflowClientConfig:async()=>{
      const chosen=preferences.adapter.getSnapshot().values["gloom.dynamicWorkflowMode"];
      const mode=["disabled","onDemand","alwaysOn"].includes(String(chosen)) ? chosen : "onDemand";
      return {mode,enabled:mode!=="disabled",offeredMode:"onDemand",source:"override"};
    },
    getOffPeakClientConfig:async()=>{
      const catalog=await models.getView();
      const providers=catalog.providers.filter(p=>p.providerId==="oMLX"||p.providerId==="DeekSuck").map(p=>({
        ...p,models:p.models.filter(m=>(m.config as {natsumLoaded?:boolean}).natsumLoaded===true),
      })).filter(p=>p.models.length);
      const enabled=providers.length>0;
      return {enabled,codingPlanActive:enabled,modelSelectionView:{...catalog,providers}};
    },
  } as unknown as Services["codingPlanSubscriptionService"];
  return {usageStatsService,codingPlanSubscriptionService};
}
