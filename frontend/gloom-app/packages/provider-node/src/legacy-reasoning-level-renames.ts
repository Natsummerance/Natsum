// 一次性改名清单：选择器必须精确匹配 Built-in 原规则，不按模型名猜测。
export const legacyReasoningLevelRenames = [
  {
    modelMatch: ".*gloom-5(?:[.\\-:/\\[].*)?",
    simplifiedModelMatch: ".*gloom-5.*",
    oldLevel: "off",
  },
  {
    modelMatch: ".*Gloom-5\\.2(?:[.\\-:/\\[].*)?",
    simplifiedModelMatch: ".*Gloom-5\\.2.*",
    oldLevel: "nothink",
  },
  {
    modelMatch: ".*Gloom-5-Turbo(?:[.\\-:/\\[].*)?",
    simplifiedModelMatch: ".*Gloom-5-Turbo.*",
    oldLevel: "off",
  },
  {
    modelMatch: ".*gloom-5\\.1(?:[.\\-:/\\[].*)?",
    simplifiedModelMatch: ".*gloom-5\\.1.*",
    oldLevel: "off",
  },
  {
    modelMatch: ".*gloom-5\\.1-highspeed(?:[.\\-:/\\[].*)?",
    simplifiedModelMatch: ".*gloom-5\\.1-highspeed.*",
    oldLevel: "off",
  },
  {
    modelMatch: ".*gloom-5v-turbo(?:[.\\-:/\\[].*)?",
    simplifiedModelMatch: ".*gloom-5v-turbo.*",
    oldLevel: "off",
  },
  {
    modelMatch: ".*gloom-4\\.7(?:[.\\-:/\\[].*)?",
    simplifiedModelMatch: ".*gloom-4\\.7.*",
    oldLevel: "off",
  },
  {
    modelMatch: ".*gloom-4\\.7-flashx(?:[.\\-:/\\[].*)?",
    simplifiedModelMatch: ".*gloom-4\\.7-flashx.*",
    oldLevel: "off",
  },
  {
    modelMatch: ".*gloom-4\\.7-flash(?:[.\\-:/\\[].*)?",
    simplifiedModelMatch: ".*gloom-4\\.7-flash.*",
    oldLevel: "off",
  },
  {
    modelMatch: ".*gloom-4\\.6(?:[.\\-:/\\[].*)?",
    simplifiedModelMatch: ".*gloom-4\\.6.*",
    oldLevel: "off",
  },
  {
    modelMatch: ".*gloom-4\\.5(?:[.\\-:/\\[].*)?",
    simplifiedModelMatch: ".*gloom-4\\.5.*",
    oldLevel: "off",
  },
  {
    modelMatch: ".*gloom-4\\.5-air(?:[.\\-:/\\[].*)?",
    simplifiedModelMatch: ".*gloom-4\\.5-air.*",
    oldLevel: "off",
  },
  {
    modelMatch: ".*kimi-k2\\.7-code(?:[.\\-:/\\[].*)?",
    simplifiedModelMatch: ".*kimi-k2\\.7-code.*",
    oldLevel: "off",
  },
  {
    modelMatch: ".*kimi-k2\\.6(?:[.\\-:/\\[].*)?",
    simplifiedModelMatch: ".*kimi-k2\\.6.*",
    oldLevel: "off",
  },
  {
    modelMatch: ".*kimi-k2\\.5(?:[.\\-:/\\[].*)?",
    simplifiedModelMatch: ".*kimi-k2\\.5.*",
    oldLevel: "off",
  },
  {
    modelMatch: ".*deepseek-v4-flash(?:[.\\-:/\\[].*)?",
    simplifiedModelMatch: ".*deepseek-v4-flash.*",
    oldLevel: "off",
  },
  {
    modelMatch: ".*deepseek-v4-pro(?:[.\\-:/\\[].*)?",
    simplifiedModelMatch: ".*deepseek-v4-pro.*",
    oldLevel: "off",
  },
  {
    modelMatch: ".*qwen3\\.5-plus(?:[.\\-:/\\[].*)?",
    simplifiedModelMatch: ".*qwen3\\.5-plus.*",
    oldLevel: "off",
  },
  {
    modelMatch: ".*qwen3\\.5-flash(?:[.\\-:/\\[].*)?",
    simplifiedModelMatch: ".*qwen3\\.5-flash.*",
    oldLevel: "off",
  },
  {
    modelMatch: ".*qwen-plus(?:[.\\-:/\\[].*)?",
    simplifiedModelMatch: ".*qwen-plus.*",
    oldLevel: "off",
  },
  {
    modelMatch: ".*qwen-flash(?:[.\\-:/\\[].*)?",
    simplifiedModelMatch: ".*qwen-flash.*",
    oldLevel: "off",
  },
  {
    modelMatch: ".*qwen3-vl-plus(?:[.\\-:/\\[].*)?",
    simplifiedModelMatch: ".*qwen3-vl-plus.*",
    oldLevel: "off",
  },
  {
    modelMatch: ".*mimo-v2\\.5(?:[.\\-:/\\[].*)?",
    simplifiedModelMatch: ".*mimo-v2\\.5.*",
    oldLevel: "off",
  },
  {
    modelMatch: ".*mimo-v2\\.5-pro(?:[.\\-:/\\[].*)?",
    simplifiedModelMatch: ".*mimo-v2\\.5-pro.*",
    oldLevel: "off",
  },
  {
    modelMatch: ".*mimo-v2-flash(?:[.\\-:/\\[].*)?",
    simplifiedModelMatch: ".*mimo-v2-flash.*",
    oldLevel: "off",
  },
] as const;
