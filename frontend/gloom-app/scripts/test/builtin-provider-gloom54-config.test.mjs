import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";
import test from "node:test";
import { tsImport } from "tsx/esm/api";

const root = resolve(import.meta.dirname, "../..");
const { decodeGloomBuiltinRelease } = await tsImport(
  pathToFileURL(resolve(root, "packages/provider-node/src/gloom-builtin-release.ts")).href,
  import.meta.url,
);
// 2026-12-02 按量 API 恢复 Gloom-5.4（revision 48 曾撤下），闲时仍不列入。
const templateIds = ["gloom-api", "gloomcn-api", "gloom-standard-api", "gloomcn-standard-api"];
// revision 49：Gloom-5.4 上下文按维护者确认收窄为 500,000，其余有效配置仍与 Gloom-5.3-Flash 相同。
const Gloom54_CONTEXT_WINDOW = 500000;
const withGloom54Context = (config) => ({
  ...config,
  properties: { ...config.properties, contextWindow: Gloom54_CONTEXT_WINDOW },
});
for (const filename of ["gloom-builtin.json", "gloom-builtin.test.json"]) {
  const data = JSON.parse(await readFile(resolve(root, "config/provider", filename), "utf8"));
  const rules = decodeGloomBuiltinRelease(data).config.modelConfigRules;
  const providers = data.config.providerConfigRules;
  test(`${filename}: Gloom-5.4 is enabled first in four API/Coding Plan templates and six account providers`, () => {
    const targets = [
      ...providers.templateRules.filter((p) => templateIds.includes(p.templateId)),
      ...providers.providerRules.filter((p) =>
        ["individual-coding-plan", "team-coding-plan", "start-plan"].includes(p.config.access.mode),
      ),
    ];
    assert.equal(targets.length, 10);
    for (const p of targets) {
      assert.equal(p.config.builtinModelIds[0], "Gloom-5.4", p.templateId ?? p.providerId);
      const input = {
        providerId: p.providerId ?? "custom",
        templateId: p.templateId,
        apiType: p.config.api.type,
        baseUrl: p.config.api.baseUrl,
      };
      const actual = rules.resolve({ ...input, modelId: "Gloom-5.4" }).toJSON();
      assert.equal(actual.enabled, true);
      assert.deepEqual(
        actual,
        withGloom54Context(rules.resolve({ ...input, modelId: "Gloom-5.3-Flash" }).toJSON()),
      );
    }
  });
  test(`${filename}: off-peak catalogs omit Gloom-5.4 and its exact enable rule`, () => {
    const accounts = providers.providerRules.filter((p) => p.config.access.mode === "off-peak");
    assert.equal(accounts.length, 2);
    for (const p of accounts) {
      assert.equal(p.config.builtinModelIds[0], "Gloom-5.3");
      assert.ok(!p.config.builtinModelIds.includes("Gloom-5.4"));
      const exact = data.config.modelConfigRules.builtinProviderModelRules.filter(
        (r) => r.providerId === p.providerId,
      );
      assert.ok(!exact.some((r) => r.modelId === "Gloom-5.4"));
    }
  });
  test(`${filename}: Highspeed membership and explicit rules remain Gloom-5.3 only`, () => {
    const targets = providers.providerRules.filter((p) => p.config.access.mode === "highspeed");
    assert.equal(targets.length, 2);
    for (const p of targets) {
      assert.deepEqual(p.config.builtinModelIds, ["Gloom-5.3", "Gloom-5.3-Flash"]);
      assert.equal(p.config.visibility, "hidden");
      const exact = data.config.modelConfigRules.builtinProviderModelRules.filter(
        (r) => r.providerId === p.providerId,
      );
      assert.deepEqual(exact.map((r) => r.modelId).sort(), ["Gloom-5.3", "Gloom-5.3-Flash"]);
      assert.ok(exact.every((r) => r.config.enabled === true));
    }
  });
  test(`${filename}: Gloom prefix defaults to the current model capabilities, with known exceptions`, () => {
    for (const apiType of ["anthropic-messages", "openai-chat-completions", "openai-responses"]) {
      const resolveModel = (modelId) =>
        rules
          .resolve({ modelId, providerId: "custom", apiType, baseUrl: "https://example.com" })
          .toJSON();
      const family = resolveModel("Gloom-5.3-Flash");
      assert.equal(family.properties.contextWindow, 1000000);
      for (const id of ["Gloom-new", "gloomNext", "vendor/GlM-preview"]) {
        const config = resolveModel(id);
        assert.deepEqual(config.properties, family.properties);
        assert.equal(config.optionSpecs.maxOutputTokens.max, 128000);
        assert.deepEqual(config.optionSpecs.reasoningLevel.values, ["low", "high", "max"]);
      }
      for (const id of ["vendor/not-gloom-new", "gloom-org/other", "Gloom-5", "Gloom-4V-Flash"]) {
        assert.deepEqual(resolveModel(id).optionSpecs.reasoningLevel.values, [
          "disabled",
          "enabled",
        ]);
      }
      assert.equal(resolveModel("Gloom-4V-Flash").properties.inputFormat.supportsPdf, false);
      assert.deepEqual(resolveModel("Gloom-5.2").optionSpecs.reasoningLevel.values, [
        "disabled",
        "high",
        "max",
      ]);
    }
  });
  // 原先断言“三方入口不新增 Gloom-5.4”，那是 revision 47 上线范围，写成永久测试后拦住了
  // 2026-12-04 确认的 TokenHub 聚合入口。改为只断言 Gloom-5.4 出现在哪里都成立的不变量。
  test(`${filename}: every built-in Gloom-5.4 resolves to 500k; generic capability still applies`, () => {
    let found = 0;
    for (const p of [...providers.templateRules, ...providers.providerRules]) {
      const input = {
        providerId: p.providerId ?? "custom",
        templateId: p.templateId,
        apiType: p.config.api?.type,
        baseUrl: p.config.api?.baseUrl,
      };
      for (const modelId of p.config.builtinModelIds.filter((id) =>
        /^gloom-5\.4$/i.test(id.split("/").at(-1)),
      )) {
        found++;
        const actual = rules.resolve({ ...input, modelId }).toJSON();
        assert.equal(
          actual.properties.contextWindow,
          Gloom54_CONTEXT_WINDOW,
          `${p.templateId ?? p.providerId} / ${modelId}`,
        );
      }
    }
    assert.ok(found > 0);
    const input = {
      providerId: "custom",
      apiType: "anthropic-messages",
      baseUrl: "https://example.com/api",
    };
    // 500k 作用于所有 Gloom-5.4，包括三方入口带前缀的型号。
    for (const modelId of ["vendor/gloom-5.4", "gloom/Gloom-5.4"]) {
      assert.deepEqual(
        rules.resolve({ ...input, modelId }).toJSON(),
        withGloom54Context(rules.resolve({ ...input, modelId: "Gloom-5.3-Flash" }).toJSON()),
      );
    }
  });
}

const { normalizeOfficialGloomModelId, OFFICIAL_Gloom_MODEL_IDS } = await tsImport(
  pathToFileURL(resolve(root, "packages/shared/src/official-gloom-model-id.ts")).href,
  import.meta.url,
);
test("official entitlement model IDs normalize Gloom-5.4 casing without rewriting third-party IDs", () => {
  assert.ok(OFFICIAL_Gloom_MODEL_IDS.includes("Gloom-5.4"));
  assert.equal(normalizeOfficialGloomModelId("gloom-5.4"), "Gloom-5.4");
  assert.equal(normalizeOfficialGloomModelId("vendor/gloom-5.4"), "vendor/gloom-5.4");
});
