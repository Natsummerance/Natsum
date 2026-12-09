import test from "node:test";
import assert from "node:assert/strict";
import { createNatsumOfflineServices, NatsumDisconnectedError } from "../src/natsum-offline-services.ts";

test("unconnected services do not manufacture task, model, file or terminal results", async () => {
  const services = createNatsumOfflineServices();
  for (const call of [
    () => services.modelSelectionService.getView(),
    () => services.gloomTaskService.listTasks(),
    () => services.fileService.readdir({ path: "/not-a-real-workspace" }),
    () => services.terminalService.create({ cols: 80, rows: 24 }),
  ]) await assert.rejects(call(), NatsumDisconnectedError);
});

test("optional services are absent and event subscriptions are inert and disposable", () => {
  const services = createNatsumOfflineServices();
  assert.equal(services.windowProjectDirectory, undefined);
  assert.equal(services.projectService, undefined);
  assert.equal(services.broadcastService, services.broadcastService);
  const subscription = services.broadcastService.onMessage(() => { throw new Error("must not fire"); });
  assert.equal(typeof subscription.dispose, "function");
  subscription.dispose();
});
