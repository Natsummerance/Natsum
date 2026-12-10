import test from "node:test";
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdtemp, mkdir, realpath, rm, symlink, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { createServer } from "node:net";
import { request as httpRequest } from "node:http";
import { once } from "node:events";
import { chromium } from "playwright-core";

const web = resolve(fileURLToPath(new URL("..", import.meta.url)));
const appRoot = resolve(web, "../..");
const serviceScript = resolve(appRoot, "../../backend/natsum-service/service.py");
const chrome = process.env.NATSUM_CHROME || "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const delay = ms => new Promise(resolveDelay => setTimeout(resolveDelay, ms));
const rawStatus = (url, headers) => new Promise((resolveStatus, reject) => {
  const req = httpRequest(url, {method: "POST", headers}, res => { res.resume(); res.on("end", () => resolveStatus(res.statusCode)); });
  req.on("error", reject);
  req.end("{}");
});

async function freePort() {
  const server = createServer();
  await new Promise((resolveListen, reject) => server.once("error", reject).listen(0, "127.0.0.1", resolveListen));
  const port = server.address().port;
  await new Promise(resolveClose => server.close(resolveClose));
  return port;
}

async function waitReady(origin, processHandle) {
  for (let index = 0; index < 300; index++) {
    if (processHandle.exitCode !== null) throw new Error(`Vite exited: ${processHandle.exitCode}`);
    try { if ((await fetch(origin)).ok) return; } catch { /* Still starting. */ }
    await delay(200);
  }
  throw new Error("Natsum Vite did not start");
}

async function openFiles(page) {
  await page.getByTestId("natsum-files-open").click();
  const files = page.getByTestId("natsum-dock-panel-files");
  await files.waitFor();
  assert.equal(await page.getByTestId("natsum-dock-tab-files").getAttribute("aria-selected"), "true");
  return files;
}

test("authorized temporary workspace opens a real file in the original Dumps preview", {timeout: 120_000}, async t => {
  const tmp = await mkdtemp(join(tmpdir(), "natsum-ui-e2e-"));
  const root = await realpath(tmp);
  const workspace = join(root, "authorized");
  const outside = join(root, "outside");
  await mkdir(workspace); await mkdir(outside); await mkdir(join(workspace, "nested"));
  await writeFile(join(workspace, "nested", "actual.txt"), "真实文件内容 Natsum\nsecond line\n");
  await writeFile(join(outside, "secret.txt"), "outside-private-sentinel");
  await symlink(outside, join(workspace, "escape"));
  const webPort = await freePort();
  const origin = `http://127.0.0.1:${webPort}`;
  const backend = spawn("python3", [serviceScript, "--workspace", workspace, "--origin", origin, "--port", "0"], {stdio: ["ignore", "pipe", "pipe"]});
  let vite, browser, production;
  t.after(async () => {
    if (browser) await browser.close();
    for (const child of [vite, backend, production]) {
      if (child && child.exitCode === null && child.signalCode === null) {
        const exited = once(child, "exit").catch(() => {});
        child.kill("SIGTERM");
        await exited;
      }
    }
    await rm(root, {recursive: true, force: true});
  });
  const readyLine = await new Promise((resolveLine, reject) => {
    let data = "";
    backend.stdout.on("data", chunk => { data += chunk; if (data.includes("\n")) resolveLine(data.split("\n")[0]); });
    backend.once("exit", code => reject(new Error(`File service failed: ${code}`)));
  });
  const backendPort = JSON.parse(readyLine).port;
  vite = spawn(resolve(appRoot, "node_modules/.bin/vite"), ["--config", "vite.natsum.config.ts"], {
    cwd: web, env: {...process.env, NATSUM_WEB_PORT: String(webPort), NATSUM_FILES_PORT: String(backendPort)}, stdio: "ignore",
  });
  await waitReady(origin, vite);
  browser = await chromium.launch({executablePath: chrome, headless: true});
  const page = await browser.newPage({viewport: {width: 1440, height: 900}});
  const otherOrigins = [];
  const apiCalls = [];
  await page.route("**/*", async route => {
    const url = new URL(route.request().url());
    if (url.origin !== origin) { otherOrigins.push(url.origin); await route.abort(); }
    else { if (url.pathname.startsWith("/natsum-files/")) apiCalls.push(url.pathname); await route.continue(); }
  });
  await page.goto(origin, {waitUntil: "domcontentloaded"});
  await page.getByText("文件服务已连接，模型与任务未连接").waitFor({timeout: 60_000});
  const files = await openFiles(page);
  await files.getByRole("button", {name: "nested", exact: true}).click();
  await files.getByRole("button", {name: "actual.txt", exact: true}).click();
  await files.locator("[data-textpreview-plain]").getByText("真实文件内容 Natsum", {exact: true}).waitFor({timeout: 10_000});
  assert.equal(await files.getByRole("button", {name: "escape", exact: true}).count(), 0);
  assert.equal(await page.getByText("outside-private-sentinel").count(), 0);
  assert(apiCalls.includes("/natsum-files/v1/workspace/info"));
  assert(apiCalls.includes("/natsum-files/v1/files/readdir"));
  assert(apiCalls.includes("/natsum-files/v1/files/read-text"));
  assert.deepEqual(otherOrigins, []);
  for (const headers of [
    {Origin: "http://evil.example", "Content-Type": "application/json"},
    {Origin: origin, Host: "evil.example", "Content-Type": "application/json"},
    {"Content-Type": "application/json"},
  ]) {
    const badProxy = await rawStatus(`${origin}/natsum-files/v1/workspace/info`, headers);
    assert.equal(badProxy, 403, `proxy must reject ${JSON.stringify(headers)}`);
  }
  const forbidden = await fetch(`http://127.0.0.1:${backendPort}/v1/workspace/info`, {
    method: "POST", headers: {Origin: "http://evil.example", "Content-Type": "application/json"}, body: "{}",
  });
  assert.equal(forbidden.status, 403);
  const backendExit = once(backend, "exit");
  backend.kill("SIGTERM");
  await backendExit;
  await files.getByRole("button", {name: "actual.txt", exact: true}).click();
  await page.getByText("本机工作区服务未就绪", {exact:true}).waitFor({timeout: 10_000});
  await files.getByText("文件服务未连接。", {exact:true}).waitFor();
  assert.equal(await files.locator("[data-textpreview-plain]").count(), 0);

  // Build a real local production bundle and serve it from the independent
  // loopback service. The production run does not start or proxy through Vite.
  const buildDir = join(root, "frontend-dist");
  const buildEnv = {...process.env, NATSUM_FILES_EMBEDDED: "1"};
  delete buildEnv.NATSUM_FILES_PORT;
  const build = spawn(resolve(appRoot, "node_modules/.bin/vite"), ["build", "--config", "vite.natsum.config.ts", "--outDir", buildDir, "--emptyOutDir"], {cwd: web, env: buildEnv, stdio: "ignore"});
  const [buildCode] = await once(build, "exit");
  assert.equal(buildCode, 0, "production bundle builds");
  const productionPort = await freePort();
  const productionOrigin = `http://127.0.0.1:${productionPort}`;
  production = spawn("python3", [serviceScript, "--workspace", workspace, "--origin", productionOrigin, "--port", String(productionPort), "--frontend-dir", buildDir], {stdio: ["ignore", "pipe", "pipe"]});
  await new Promise((resolveLine, reject) => {
    let data = "";
    production.stdout.on("data", chunk => { data += chunk; if (data.includes("\n")) resolveLine(); });
    production.once("exit", code => reject(new Error(`Production service failed: ${code}`)));
  });
  const productionPage = await browser.newPage({viewport: {width: 1440, height: 900}});
  const productionOtherOrigins = [];
  await productionPage.route("**/*", async route => {
    const url = new URL(route.request().url());
    if (url.origin !== productionOrigin) { productionOtherOrigins.push(url.origin); await route.abort(); }
    else await route.continue();
  });
  await productionPage.goto(productionOrigin, {waitUntil: "domcontentloaded"});
  await productionPage.getByText("文件服务已连接，模型与任务未连接").waitFor({timeout: 30_000});
  const productionFiles = await openFiles(productionPage);
  await productionFiles.getByRole("button", {name: "nested", exact: true}).click();
  await productionFiles.getByRole("button", {name: "actual.txt", exact: true}).click();
  await productionFiles.locator("[data-textpreview-plain]").getByText("真实文件内容 Natsum", {exact: true}).waitFor({timeout: 10_000});
  assert.deepEqual(productionOtherOrigins, []);
  for (const headers of [
    {Origin: "http://evil.example", "Content-Type": "application/json"},
    {Origin: productionOrigin, Host: "evil.example", "Content-Type": "application/json"},
    {"Content-Type": "application/json"},
  ]) {
    const badDirect = await rawStatus(`${productionOrigin}/natsum-files/v1/workspace/info`, headers);
    assert.equal(badDirect, 403);
  }
});
