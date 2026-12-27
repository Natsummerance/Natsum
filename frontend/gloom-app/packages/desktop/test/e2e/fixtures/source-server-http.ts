import { registerHooks } from "node:module";

// Natsum 把唯一的 CLI 源码放在后端，Node 从那里找不到桌面工作区的依赖。
// 仅在导入这份源码时复用夹具自身的依赖位置，尤其要共享同一份服务标识。
async function loadHttpEntry() {
  const source = new URL(
    "../../../../../../../backend/natsum-source-server/vendor/gloom-server-cli/src/",
    import.meta.url,
  );
  const hooks = registerHooks({
    resolve(name, context, next) {
      if (
        context.parentURL?.startsWith(source.href) &&
        (name.startsWith("@gloom/") || name.startsWith("@hono/") || name === "hono")
      ) {
        return next(name, { ...context, parentURL: import.meta.url });
      }
      return next(name, context);
    },
  });
  try {
    return await import("../../../../../../../backend/natsum-source-server/vendor/gloom-server-cli/src/server-core/http.js");
  } finally {
    hooks.deregister();
  }
}

export const { createCoreHttpServer } = await loadHttpEntry();
