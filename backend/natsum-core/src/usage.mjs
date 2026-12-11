import {queryAppUsage,buildAppUsageSnapshot,resolveTzOffsetMs} from "./upstream-usage.mjs";
export async function usageSnapshot(db,{workspace,scope="workspace",range="7d",timeZone="UTC"}) {
  if(!['workspace','host'].includes(scope))throw Error('Invalid usage scope');
  if(!["all","7d","30d"].includes(range))throw Error("Invalid usage range");
  const generatedAt=Date.now(),tzOffsetMs=resolveTzOffsetMs(timeZone,generatedAt);
  const midnight=Math.floor((generatedAt+tzOffsetMs)/86400000)*86400000-tzOffsetMs;
  const since=range==="all"?0:midnight-(range==="7d"?6:29)*86400000;
  db.exec(INSERT_SQL);
  db.prepare("DELETE FROM usage_scope").run();
  db.prepare("INSERT INTO usage_scope VALUES (?)").run(scope==='host'?null:workspace);
  const options={range,timeZone,tzOffsetMs,generatedAt,since,until:generatedAt};
  return buildAppUsageSnapshot(await queryAppUsage(db,options),options);
}
// ── 使用统计快照（UsageStatsSnapshot）─────────────────────────────────
// usageStatsService.getSnapshot 的本地数据源：按 workspace 聚合 history_turns，
// 形状对照 @gloom/shared usage-stats 的 UsageStatsSnapshot（上游 monitor 映射
// bigmodelUsageMonitorMapper 的字段语义）。与 appUsage 的差别：
// - token 直接取 turn usage 真实值（total_tokens 缺失时回退 prompt+completion），
//   不再要求 turn 必须有完整 usage 字段；字符数取 text/answer/reasoning 长度和。
// - 日序列按 timeZone 归桶并补齐空白日期；streak/活跃天数算法与 buildAppUsageSnapshot 一致。
// - heatmap 沿用上游先例：设置页不再渲染，保留空结构满足类型。
const STATS_CHAR_DIVISOR=3;
export async function usageStatsSnapshot(db,{workspace,scope="workspace",range="7d",timeZone="UTC"}) {
  if(!['workspace','host'].includes(scope))throw Error('Invalid usage scope');
  if(!["all","7d","30d"].includes(range))throw Error("Invalid usage range");
  const generatedAt=Date.now(),tzOffsetMs=resolveTzOffsetMs(timeZone,generatedAt);
  const midnight=Math.floor((generatedAt+tzOffsetMs)/86400000)*86400000-tzOffsetMs;
  const since=range==="all"?0:midnight-(range==="7d"?6:29)*86400000;
  db.exec(INSERT_SQL);
  db.prepare("DELETE FROM usage_scope").run();
  db.prepare("INSERT INTO usage_scope VALUES (?)").run(scope==='host'?null:workspace);
  const dayIndex=ts=>Math.floor((ts+tzOffsetMs)/86400000);
  const dateOf=di=>new Date(di*86400000).toISOString().slice(0,10);
  const turns=db.prepare([
    "SELECT session_id,",
    "json_extract(turn_json,'$.started') AS started_at,",
    "json_extract(turn_json,'$.ended') AS ended_at,",
    "json_extract(turn_json,'$.state') AS state,",
    "json_extract(turn_json,'$.model') AS model_id,",
    "coalesce(json_extract(turn_json,'$.usage.total_tokens'),",
    "coalesce(json_extract(turn_json,'$.usage.prompt_tokens'),0)+coalesce(json_extract(turn_json,'$.usage.completion_tokens'),0),0) AS tokens,",
    "coalesce(json_extract(turn_json,'$.usage.prompt_tokens'),0) AS input_tokens,",
    "coalesce(json_extract(turn_json,'$.usage.completion_tokens'),0) AS output_tokens,",
    "coalesce(length(json_extract(turn_json,'$.text')),0)+coalesce(length(json_extract(turn_json,'$.answer')),0)+coalesce(length(json_extract(turn_json,'$.reasoning')),0) AS characters",
    "FROM history_turns",
    "WHERE ((SELECT workspace FROM usage_scope) IS NULL OR workspace=(SELECT workspace FROM usage_scope))",
    "AND json_extract(turn_json,'$.started') IS NOT NULL"
  ].join("\n")).all();
  const rows=turns.filter(row=>Number(row.started_at)>=since&&Number(row.started_at)<=generatedAt);
  // 按天/会话/模型/小时归桶；completedSuccess 的 ended-started 累计为会话时长。
  const days=new Map(),sessions=new Map(),models=new Map();
  for(const row of rows){
    const started=Number(row.started_at),tokens=Number(row.tokens)||0,characters=Number(row.characters)||0;
    const di=dayIndex(started);
    let day=days.get(di);
    if(!day){day={dayIndex:di,characters:0,tokens:0,sessions:new Set(),turns:0,hours:new Map()};days.set(di,day);}
    day.characters+=characters;day.tokens+=tokens;day.turns+=1;day.sessions.add(row.session_id);
    const hour=Math.floor(((started+tzOffsetMs)%86400000)/3600000);
    let hourAgg=day.hours.get(hour);
    if(!hourAgg){hourAgg={tokens:0,messages:0};day.hours.set(hour,hourAgg);}
    hourAgg.tokens+=tokens;hourAgg.messages+=1;
    let session=sessions.get(row.session_id);
    if(!session){session={durationMs:0};sessions.set(row.session_id,session);}
    const ended=Number(row.ended_at);
    if(row.state==='completedSuccess'&&Number.isFinite(ended)&&ended>started)session.durationMs+=ended-started;
    const modelId=row.model_id??null;
    let model=models.get(modelId);
    if(!model){model={modelId,characters:0,tokens:0,inputTokens:0,outputTokens:0,sessions:new Set(),turns:0};models.set(modelId,model);}
    model.characters+=characters;model.tokens+=tokens;
    model.inputTokens+=Number(row.input_tokens)||0;model.outputTokens+=Number(row.output_tokens)||0;
    model.sessions.add(row.session_id);model.turns+=1;
  }
  // 工具调用按天计数；dailyCalls 与下方日序列对齐补 0。
  const toolRows=db.prepare([
    "SELECT json_extract(tool.value,'$.name') AS tool_name,",
    "json_extract(turn_json,'$.started') AS started_at",
    "FROM history_turns,json_each(turn_json,'$.tools') AS tool",
    "WHERE ((SELECT workspace FROM usage_scope) IS NULL OR workspace=(SELECT workspace FROM usage_scope))",
    "AND json_extract(turn_json,'$.started') IS NOT NULL"
  ].join("\n")).all().filter(row=>typeof row.tool_name==='string'&&row.tool_name.trim().length>0&&Number(row.started_at)>=since&&Number(row.started_at)<=generatedAt);
  const endDayIndex=dayIndex(generatedAt);
  let startDayIndex;
  if(range!=="all")startDayIndex=dayIndex(since);
  else if(days.size===0)startDayIndex=endDayIndex;
  else startDayIndex=Math.min(...[...days.keys()]);
  const daySummary=di=>{
    const day=days.get(di);
    return {date:dateOf(di),label:dateOf(di),totalCharacters:day?.characters??0,totalEstimatedTokens:day?.tokens??0,
      sessionCount:day?.sessions.size??0,messageCount:day?.turns??0,activityScore:day?.tokens??0};
  };
  const daily=[];
  for(let di=startDayIndex;di<=endDayIndex;di++)daily.push(daySummary(di));
  // 活跃/streak 算法与 buildAppUsageSnapshot 相同：从当日向前累计，中断即止。
  let activeDays=0,currentStreakDays=0,longestStreakDays=0,runningStreakDays=0,streakBroken=false;
  for(let di=endDayIndex;di>=startDayIndex;di--){
    const tokens=days.get(di)?.tokens??0;
    if(tokens>0){
      activeDays++;runningStreakDays++;
      longestStreakDays=Math.max(longestStreakDays,runningStreakDays);
      if(!streakBroken)currentStreakDays++;
    }else if(!streakBroken){streakBroken=true;runningStreakDays=0;}
    else runningStreakDays=0;
  }
  let mostActiveDay=null;
  for(const item of daily){
    if(item.totalEstimatedTokens>0&&(mostActiveDay===null||item.totalEstimatedTokens>mostActiveDay.totalEstimatedTokens))mostActiveDay=item;
  }
  let peakHour=null;
  for(const day of days.values())for(const [hour,agg] of day.hours){
    if(agg.tokens>0&&(peakHour===null||agg.tokens>peakHour.totalEstimatedTokens))peakHour={hour,totalEstimatedTokens:agg.tokens,messageCount:agg.messages};
  }
  const activeIndexes=[...days.values()].filter(day=>(day.tokens??0)>0).map(day=>day.dayIndex).sort((a,b)=>a-b);
  const firstActivityDate=activeIndexes.length>0?dateOf(activeIndexes[0]):null;
  const lastActivityDate=activeIndexes.length>0?dateOf(activeIndexes[activeIndexes.length-1]):null;
  let longestSessionMs=0;
  for(const session of sessions.values())longestSessionMs=Math.max(longestSessionMs,session.durationMs);
  const modelList=[...models.values()].sort((a,b)=>b.tokens-a.tokens);
  const totalModelTokens=modelList.reduce((sum,model)=>sum+model.tokens,0);
  const favoriteModel=modelList[0]
    ?{modelId:modelList[0].modelId,totalCharacters:modelList[0].characters,totalEstimatedTokens:modelList[0].tokens,
       share:totalModelTokens>0?modelList[0].tokens/totalModelTokens:0}
    :null;
  const totalCharacters=[...days.values()].reduce((sum,day)=>sum+day.characters,0);
  const totalEstimatedTokens=[...days.values()].reduce((sum,day)=>sum+day.tokens,0);
  const modelUsages=modelList.map(model=>({
    modelId:model.modelId,totalCharacters:model.characters,totalEstimatedTokens:model.tokens,
    // monitor 来源没有输入/输出字符拆分，沿用上游约定按字符≈token×divisor 折算。
    inputCharacters:model.inputTokens*STATS_CHAR_DIVISOR,inputEstimatedTokens:model.inputTokens,
    outputCharacters:model.outputTokens*STATS_CHAR_DIVISOR,outputEstimatedTokens:model.outputTokens,
    sessionCount:model.sessions.size,messageCount:model.turns,
    share:totalModelTokens>0?model.tokens/totalModelTokens:0
  }));
  const toolDayMap=new Map(),toolTotals=new Map();
  for(const row of toolRows){
    const name=row.tool_name;
    let byDay=toolDayMap.get(name);
    if(!byDay){byDay=new Map();toolDayMap.set(name,byDay);}
    const di=dayIndex(Number(row.started_at));
    byDay.set(di,(byDay.get(di)??0)+1);
    toolTotals.set(name,(toolTotals.get(name)??0)+1);
  }
  const tools=[...toolTotals.entries()].map(([name,totalCalls])=>({
    toolCode:name,displayName:name,totalCalls,
    dailyCalls:daily.map((_,index)=>toolDayMap.get(name)?.get(startDayIndex+index)??0)
  })).sort((a,b)=>b.totalCalls-a.totalCalls);
  return {
    range,generatedAt,timeZone,estimatedTokenCharDivisor:STATS_CHAR_DIVISOR,
    summary:{
      totalSessions:sessions.size,totalMessages:rows.length,totalCharacters,totalEstimatedTokens,
      activeDays,mostActiveDay,favoriteModel,longestSessionMs,
      longestStreakDays,currentStreakDays,firstActivityDate,lastActivityDate,peakHour
    },
    daily,
    // 热力图已从设置页移除（上游同此先例）；保留空结构满足类型，startDate/endDate 仍给真实边界。
    heatmap:{startDate:firstActivityDate,endDate:lastActivityDate,
      maxActivityScore:daily.reduce((max,day)=>day.activityScore>max?day.activityScore:max,0),
      weeks:[],monthLabels:[]},
    models:modelUsages,
    source:"local",
    tools
  };
}
const INSERT_SQL = [
  "CREATE TEMP TABLE IF NOT EXISTS usage_scope(workspace TEXT);",
  "CREATE TEMP VIEW IF NOT EXISTS model_usage AS",
  "SELECT json_extract(turn_json,'$.model') AS model_id,",
  "json_extract(turn_json,'$.started') AS started_at,",
  "CASE WHEN json_extract(turn_json,'$.state')='failed' THEN 'error' ELSE 'completed' END AS status,",
  "json_extract(turn_json,'$.usage.prompt_tokens') AS input_tokens,",
  "json_extract(turn_json,'$.usage.completion_tokens') AS output_tokens,",
  "coalesce(json_extract(turn_json,'$.usage.total_tokens'),json_extract(turn_json,'$.usage.prompt_tokens')+json_extract(turn_json,'$.usage.completion_tokens')) AS computed_total_tokens,",
  "json_extract(turn_json,'$.usage.reasoning_tokens') AS reasoning_tokens,",
  "json_extract(turn_json,'$.usage.cache_creation_tokens') AS cache_creation_input_tokens,",
  "json_extract(turn_json,'$.usage.cached_tokens') AS cache_read_input_tokens,",
  "coalesce(json_extract(turn_json,'$.firstToken')-json_extract(turn_json,'$.started'),json_extract(turn_json,'$.usage.time_to_first_token')*1000) AS time_to_first_token_ms",
  "FROM history_turns WHERE ((SELECT workspace FROM usage_scope) IS NULL OR workspace=(SELECT workspace FROM usage_scope))",
  "AND json_type(turn_json,'$.usage.prompt_tokens') IN ('integer','real')",
  "AND json_type(turn_json,'$.usage.completion_tokens') IN ('integer','real');",
  "CREATE TEMP VIEW IF NOT EXISTS turn_usage AS",
  "SELECT session_id,json_extract(turn_json,'$.started') AS started_at,",
  "json_extract(turn_json,'$.ended')-json_extract(turn_json,'$.started') AS duration_ms,",
  "CASE WHEN json_extract(turn_json,'$.state')='completedSuccess' THEN 'completed' ELSE 'error' END AS status",
  "FROM history_turns WHERE ((SELECT workspace FROM usage_scope) IS NULL OR workspace=(SELECT workspace FROM usage_scope));",
  "CREATE TEMP VIEW IF NOT EXISTS tool_usage AS",
  "SELECT json_extract(tool.value,'$.name') AS tool_name,",
  "json_extract(tool.value,'$.started') AS started_at,",
  "json_extract(tool.value,'$.ended')-json_extract(tool.value,'$.started') AS duration_ms,",
  "CASE WHEN json_extract(tool.value,'$.state')='failed' THEN 'error' ELSE 'completed' END AS status",
  "FROM history_turns,json_each(turn_json,'$.tools') AS tool WHERE ((SELECT workspace FROM usage_scope) IS NULL OR workspace=(SELECT workspace FROM usage_scope));"
].join("\n");

