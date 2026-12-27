import { defineConfig } from "vite";
import { createRequire } from "node:module";
import { createHash } from "node:crypto";
import { readFileSync, readdirSync, writeFileSync } from "node:fs";
import { request as httpRequest } from "node:http";
import { fileURLToPath } from "node:url";
import original from "./vite.config.js";
import { dumpsSettingsAliases, dumpsTrajectoryResolver } from "../../../dumps-bridge/settings-aliases.mjs";

// The isolated Natsum entry must never inherit the original OAuth/remote/3030 proxies.
export default defineConfig(async (env) => {
  const resolved = typeof original === "function" ? await original(env) : await original;
  const portValue = process.env.NATSUM_FILES_PORT;
  const webPortValue = process.env.NATSUM_WEB_PORT ?? "5188";
  const validPort = (value: string) => /^[1-9][0-9]{0,4}$/.test(value) && Number(value) <= 65535;
  if (portValue !== undefined && !validPort(portValue)) throw new Error("NATSUM_FILES_PORT must be an explicit valid port");
  if (!validPort(webPortValue)) throw new Error("NATSUM_WEB_PORT must be a valid port");
  const proxyEnabled = portValue !== undefined;
  const embeddedBuild = process.env.NATSUM_FILES_EMBEDDED === "1" && env.command === "build";
  const filesEnabled = proxyEnabled || embeddedBuild;
  return {
    ...resolved,
    // The same build loads at the desktop root and per-device Pocket URLs.
    ...(embeddedBuild ? { base: "./" } : {}),
    resolve: {
      ...resolved.resolve,
      alias: [
        { find: "@natsum/dumps-performance", replacement: fileURLToPath(new URL("../../../dumps-bridge/src/composer-performance.tsx", import.meta.url)) },
        { find: "@natsum/dumps-workspace", replacement: fileURLToPath(new URL("../../../dumps-bridge/src/workspace-tree.tsx", import.meta.url)) },
        { find: "@natsum/dumps-manager", replacement: fileURLToPath(new URL("../../../dumps-bridge/src/plugin-manager.tsx", import.meta.url)) },
        { find: "@natsum/dumps-settings", replacement: fileURLToPath(new URL("../../../dumps-bridge/src/settings-surface.tsx", import.meta.url)) },
        { find: "@natsum/dumps-plugins", replacement: fileURLToPath(new URL("../../../dumps-bridge/src/plugin-surface.tsx", import.meta.url)) },
        { find: "@natsum/frontend-protocol", replacement: fileURLToPath(new URL("../../../natsum-protocol/src/index.mjs", import.meta.url)) },
        ...dumpsSettingsAliases(createRequire(import.meta.url)),
        ...(Array.isArray(resolved.resolve?.alias) ? resolved.resolve.alias : []),
      ],
    },
    appType: "mpa",
    plugins: [
      dumpsTrajectoryResolver(createRequire(import.meta.url)),
      // Dumps 运行时资产：dev 由中间件伺服，build 必须把 dumps-host/public
      // 原样拷进 <outDir>/assets/dumps，否则 /assets/dumps/runtime.js 404，
      // 所有 DumpsNativeSlot 挂载点为空。
      (() => {
        const req = createRequire(import.meta.url);
        const nodePath = req("node:path");
        const nodeFs = req("node:fs");
        let outDir = "";
        return {
          name: "natsum-dumps-runtime-assets",
          apply: "build" as const,
          configResolved(config: { root?: string; build?: { outDir?: string } }) {
            outDir = nodePath.resolve(config.root ?? process.cwd(), config.build?.outDir ?? "dist");
          },
          closeBundle() {
            nodeFs.cpSync(
              fileURLToPath(new URL("../../../dumps-host/public", import.meta.url)),
              nodePath.join(outDir || "dist", "assets", "dumps"),
              { recursive: true },
            );
            if (!embeddedBuild) return;
            // Pocket 仅复用与桌面同一版本的内置模块。Dumps 的固定文件名本身不含版本。
            const entry = nodePath.join(outDir, "natsum.html");
            const assets = nodePath.join(outDir, "assets");
            const modules = [
              ...["runtime", "environment", "bootstrap", "kernel", "carriers", "plugins"].map(name => "dumps/" + name + ".js"),
              ...["react", "react-jsx-runtime", "react-dom", "react-dom-client", "react-virtual", "rolldown-runtime"]
                .map(name => "dumps/plugins/@dumps/dumps-client-ui-react/client." + name + ".js"),
              ...readdirSync(assets).filter(name => /^(?:diffs\.worker|wasm)-[A-Za-z0-9_-]{8,}\.js$/.test(name)).sort(),
            ];
            const tags = modules.map(name => {
              const digest = createHash("sha256").update(readFileSync(nodePath.join(assets, name))).digest("hex");
              return '<meta name="natsum-module" content="/assets/' + name + ' ' + digest + '">';
            });
            const html = readFileSync(entry, "utf8");
            writeFileSync(entry, html.replace("</head>", tags.join("\n") + "\n</head>"));
          },
        };
      })(),
      ...(Array.isArray(resolved.plugins) ? resolved.plugins : [resolved.plugins].filter(Boolean)),
      {
        name: "natsum-isolated-entry",
        enforce: "pre",
        transformIndexHtml(html) {
          return filesEnabled ? html.replace("connect-src 'none'", "connect-src 'self'") : html;
        },
        configureServer(server) {
          const serveStatic = createRequire(import.meta.url)("serve-static");
          const pluginRoot = fileURLToPath(new URL("../../../dumps-host/public", import.meta.url));
          const plugins = serveStatic(pluginRoot, {index:false, redirect:false, fallthrough:false,
            setHeaders(res: import("node:http").ServerResponse) {
              res.setHeader("Cache-Control", "no-store");
              res.setHeader("X-Content-Type-Options", "nosniff");
            }});
          server.middlewares.use("/assets/dumps", (req, res, next) => {
            if (req.headers.host !== `127.0.0.1:${webPortValue}`) {
              res.statusCode = 403;
              res.end();
              return;
            }
            plugins(req, res, next);
          });
          server.middlewares.use((req, res, next) => {
            const path = (req.url ?? "").split("?", 1)[0];
            if (path === "/") req.url = "/natsum.html";
            if (path === "/natsum-files" || path?.startsWith("/natsum-files/")) {
              const count = (name: string) => req.rawHeaders.filter((_, index) => index % 2 === 0 && req.rawHeaders[index]?.toLowerCase() === name).length;
              const allowedPaths = new Set(["/natsum-files/v1/workspace/info", "/natsum-files/v1/files/readdir", "/natsum-files/v1/files/read-text", "/natsum-files/v1/natsum/models", "/natsum-files/v1/natsum/chat", "/natsum-files/v1/natsum/chat/cancel", ...["gloom", "site", "services", "kernels", "cc-switch", "auth/setup", "history", "modes", "settings", "workflow", "terminal", "mcp", "approval", "question", "runs", "remote", "forge", "search-files", "auth/session", "auth/login", "auth/register", "auth/logout"].map(name => "/natsum-files/v1/natsum/" + name)]);
              if (!proxyEnabled || count("origin") !== 1 || count("host") !== 1 || req.headers.origin !== `http://127.0.0.1:${webPortValue}` || req.headers.host !== `127.0.0.1:${webPortValue}` || req.url !== path || !allowedPaths.has(path) || !["POST", "OPTIONS"].includes(req.method ?? "")) {
                res.statusCode = 403;
                res.end("Untrusted file service request");
                return;
              }
              // Validate the browser-facing request before setting the Host
              // required by the independently bound loopback file service.
              const headers: Record<string, string> = {host: `127.0.0.1:${portValue}`, origin: req.headers.origin};
              for (const name of ["content-type", "content-length", "transfer-encoding", "access-control-request-method", "access-control-request-headers"]) {
                const value = req.headers[name];
                if (typeof value === "string") headers[name] = value;
              }
              if (["gloom", "site", "services", "kernels", "cc-switch", "terminal", "mcp", "approval", "question", "remote", "modes", "settings"].some(op => path === "/natsum-files/v1/natsum/" + op)
                  && req.headers["x-natsum-intent"] === "1") headers["x-natsum-intent"] = "1";
              if (path === "/natsum-files/v1/natsum/site" || path.startsWith("/natsum-files/v1/natsum/auth/")) {
                if (req.headers["x-natsum-intent"] === "1") headers["x-natsum-intent"] = "1";
                if (req.headers.cookie) headers.cookie = req.headers.cookie;
              }
              const upstream = httpRequest({hostname: "127.0.0.1", port: Number(portValue), method: req.method, path, headers}, response => {
                res.writeHead(response.statusCode ?? 502, response.headers);
                response.pipe(res);
              });
              upstream.on("error", () => {
                if (!res.headersSent) { res.statusCode = 503; res.setHeader("Content-Type", "application/json"); res.end('{"error":{"code":"unavailable","message":"File service unavailable"}}'); }
                else res.destroy();
              });
              req.on("aborted", () => upstream.destroy());
              res.on("close", () => { if (!res.writableEnded) upstream.destroy(); });
              req.pipe(upstream);
              return;
            }
            if (path === "/index.html" || path === "/ws" || path?.startsWith("/api/")) {
              res.statusCode = 503;
              res.end("Natsum is disconnected");
              return;
            }
            next();
          });
        },
      },
    ],
    server: {
      ...resolved.server,
      host: "127.0.0.1", port: Number(webPortValue), strictPort: true,
      proxy: {},
    },
    define: {
      ...resolved.define,
      "import.meta.env.VITE_NATSUM_FILES_ENABLED": JSON.stringify(filesEnabled),
      "import.meta.env.VITE_GLOOM_BASE_URL": JSON.stringify(""),
      "import.meta.env.VITE_GLOOM_ENDPOINT_ORIGIN": JSON.stringify(""),
      "import.meta.env.VITE_GLOOM_OAUTH_ORIGIN": JSON.stringify(""),
      "import.meta.env.VITE_GLOOM_CN_OAUTH_ORIGIN": JSON.stringify(""),
      "import.meta.env.VITE_GLOOM_OAUTH_CLIENT_ID": JSON.stringify(""),
    },
    build: { ...resolved.build, rollupOptions: { input: "natsum.html" } },
  };
});
