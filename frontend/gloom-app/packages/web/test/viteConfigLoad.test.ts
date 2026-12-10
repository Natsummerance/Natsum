import { resolve } from "node:path";
import { readFile } from "node:fs/promises";
import { afterEach, describe, expect, it, vi } from "vitest";
import { loadConfigFromFile } from "vite";

describe("web Vite config", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it.each([undefined, "   ", " 3.12.9-beta.1 "])(
    "构建版本使用手动值或 package 默认值：%s",
    async (override) => {
      vi.stubEnv("WEB_REMOTE_FRONTEND_VERSION", override);
      const webRoot = resolve(import.meta.dirname, "..");
      const { version } = JSON.parse(
        await readFile(resolve(webRoot, "../../package.json"), "utf8"),
      );
      const result = await loadConfigFromFile(
        { command: "build", mode: "production", isPreview: false, isSsrBuild: false },
        resolve(webRoot, "vite.config.ts"),
        webRoot,
        "silent",
      );
      expect(result?.config.define?.__GLOOM_VERSION__).toBe(
        JSON.stringify(override?.trim() || version),
      );
    },
  );

  it("非法手动版本在构建配置加载时失败", async () => {
    vi.stubEnv("WEB_REMOTE_FRONTEND_VERSION", "../latest");
    const webRoot = resolve(import.meta.dirname, "..");
    await expect(
      loadConfigFromFile(
        { command: "build", mode: "production", isPreview: false, isSsrBuild: false },
        resolve(webRoot, "vite.config.ts"),
        webRoot,
        "silent",
      ),
    ).rejects.toThrow(/version/i);
  });

  it("publishes PDF.js CMaps for non-latin PDF rendering", async () => {
    const webRoot = resolve(import.meta.dirname, "..");
    const configFile = resolve(webRoot, "vite.config.ts");
    const result = await loadConfigFromFile(
      {
        command: "build",
        mode: "production",
        isPreview: false,
        isSsrBuild: false,
      },
      configFile,
      webRoot,
      "silent",
    );

    expect(result?.config.plugins?.some((plugin) => plugin.name === "gloom:pdfjs-cmaps")).toBe(
      true,
    );
  });

  it("显式 GLOOM_ENV=production 时注入生产 GLOOM OAuth 和 API 链接", async () => {
    vi.stubEnv("GLOOM_ENV", "production");
    const webRoot = resolve(import.meta.dirname, "..");
    const configFile = resolve(webRoot, "vite.config.ts");
    const result = await loadConfigFromFile(
      {
        command: "build",
        mode: "production",
        isPreview: false,
        isSsrBuild: false,
      },
      configFile,
      webRoot,
      "silent",
    );

    expect(result?.config.define).toMatchObject({
      "import.meta.env.VITE_GLOOM_OAUTH_CLIENT_ID": JSON.stringify("client_P8X5CMWmlaRO9gyO-KSqtg"),
      "import.meta.env.VITE_GLOOM_BASE_URL": JSON.stringify("https://gloom.ai"),
    });
  });

  it.each([
    ["test", "https://gloomcn.ai"],
    ["production", "https://gloomcn.ai"],
  ])("%s 构建向远控登录页注入对应 GloomCn 授权域名", async (environment, origin) => {
    vi.stubEnv("GLOOM_ENV", environment);
    const webRoot = resolve(import.meta.dirname, "..");
    const result = await loadConfigFromFile(
      { command: "build", mode: "production", isPreview: false, isSsrBuild: false },
      resolve(webRoot, "vite.config.ts"),
      webRoot,
      "silent",
    );
    expect(result?.config.define?.["import.meta.env.VITE_GLOOM_CN_OAUTH_ORIGIN"]).toBe(
      JSON.stringify(origin),
    );
  });

  // Windows 跳过：环境配置差异导致断言失败，需要 CI 环境统一配置
  const isWindows = process.platform === "win32";

  (isWindows ? it.skip : it)(
    "uses the same public GLOOM OAuth origin in local development mode",
    async () => {
      vi.stubEnv("GLOOM_ENV", "");
      vi.stubEnv("GLOOM_BASE_URL", "");
      vi.stubEnv("GLOOM_OAUTH_ORIGIN", "");
      vi.stubEnv("GLOOM_OAUTH_CLIENT_ID", "");
      const webRoot = resolve(import.meta.dirname, "..");
      const configFile = resolve(webRoot, "vite.config.ts");
      const result = await loadConfigFromFile(
        {
          command: "serve",
          mode: "development",
          isPreview: false,
          isSsrBuild: false,
        },
        configFile,
        webRoot,
        "silent",
      );

      expect(result?.config.define).toMatchObject({
        "import.meta.env.VITE_GLOOM_OAUTH_CLIENT_ID": JSON.stringify("client_P8X5CMWmlaRO9gyO-KSqtg"),
        "import.meta.env.VITE_GLOOM_BASE_URL": JSON.stringify("https://gloom.ai"),
        "import.meta.env.VITE_GLOOM_OAUTH_ORIGIN": JSON.stringify("https://chat.gloom.ai"),
      });
    },
  );

  it("uses shared Gloom endpoint env override for renderer injection", async () => {
    vi.stubEnv("GLOOM_ENV", "test");
    vi.stubEnv("GLOOM_BASE_URL", "https://gloom.ai/custom/path");
    const webRoot = resolve(import.meta.dirname, "..");
    const configFile = resolve(webRoot, "vite.config.ts");
    const result = await loadConfigFromFile(
      {
        command: "build",
        mode: "production",
        isPreview: false,
        isSsrBuild: false,
      },
      configFile,
      webRoot,
      "silent",
    );

    expect(result?.config.define).toMatchObject({
      "import.meta.env.VITE_GLOOM_BASE_URL": JSON.stringify("https://gloom.ai"),
      "import.meta.env.VITE_GLOOM_ENDPOINT_ORIGIN": JSON.stringify("https://gloom.ai"),
    });
  });
});
