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

