// 冻结本次改名表与 SQL：不能改旧 migration 或引用会随发布变化的实时目录。
// 只改当前选择，旧字段/历史来源/闲时绑定原样保留；坏 JSON 不影响启动。
export const OFFICIAL_Gloom_SELECTION_MIGRATION_SQL = `
UPDATE automations
SET model_selection = json_set(model_selection, '$.modelId',
  CASE lower(json_extract(model_selection, '$.modelId'))
    WHEN 'gloom-5.3' THEN 'Gloom-5.3'
    WHEN 'gloom-5.3-flash' THEN 'Gloom-5.3-Flash'
    WHEN 'gloom-5v-turbo' THEN 'Gloom-5V-Turbo'
    WHEN 'gloom-5.2' THEN 'Gloom-5.2'
    WHEN 'gloom-5.1' THEN 'Gloom-5.1'
    WHEN 'gloom-5.1-highspeed' THEN 'Gloom-5.1-Highspeed'
    WHEN 'gloom-5' THEN 'Gloom-5'
    WHEN 'gloom-5-turbo' THEN 'Gloom-5-Turbo'
    WHEN 'gloom-4.7' THEN 'Gloom-4.7'
    WHEN 'gloom-4.7-flashx' THEN 'Gloom-4.7-FlashX'
    WHEN 'gloom-4.7-flash' THEN 'Gloom-4.7-Flash'
    WHEN 'gloom-4.6' THEN 'Gloom-4.6'
    WHEN 'gloom-4.5-air' THEN 'Gloom-4.5-Air'
    WHEN 'gloom-4.5' THEN 'Gloom-4.5'
    WHEN 'gloom-4.6v' THEN 'Gloom-4.6V'
    WHEN 'gloom-4.6v-flash' THEN 'Gloom-4.6V-Flash'
    WHEN 'gloom-4.6v-flashx' THEN 'Gloom-4.6V-FlashX'
    WHEN 'gloom-4.1v-thinking-flashx' THEN 'Gloom-4.1V-Thinking-FlashX'
    WHEN 'gloom-4.1v-thinking-flash' THEN 'Gloom-4.1V-Thinking-Flash'
    WHEN 'gloom-4-flashx-250414' THEN 'Gloom-4-FlashX-250414'
    WHEN 'gloom-4-flash-250414' THEN 'Gloom-4-Flash-250414'
    WHEN 'gloom-4v-flash' THEN 'Gloom-4V-Flash'
    ELSE json_extract(model_selection, '$.modelId')
  END)
WHERE CASE WHEN json_valid(model_selection) THEN
  json_extract(model_selection, '$.providerId') IN ('account:gloom-start-plan', 'account:gloomcn-start-plan', 'account:gloom-individual-coding-plan', 'account:gloomcn-individual-coding-plan', 'account:gloom-team-coding-plan', 'account:gloomcn-team-coding-plan')
  AND lower(json_extract(model_selection, '$.modelId')) IN ('gloom-5.3', 'gloom-5.3-flash', 'gloom-5v-turbo', 'gloom-5.2', 'gloom-5.1', 'gloom-5.1-highspeed', 'gloom-5', 'gloom-5-turbo', 'gloom-4.7', 'gloom-4.7-flashx', 'gloom-4.7-flash', 'gloom-4.6', 'gloom-4.5-air', 'gloom-4.5', 'gloom-4.6v', 'gloom-4.6v-flash', 'gloom-4.6v-flashx', 'gloom-4.1v-thinking-flashx', 'gloom-4.1v-thinking-flash', 'gloom-4-flashx-250414', 'gloom-4-flash-250414', 'gloom-4v-flash')
  ELSE 0 END;
`;
