import { normalizeFeatureBoundaryGraph, type FeatureBoundaryGraph } from "./contract.js";

export function exampleDevDocs(): FeatureBoundaryGraph {
  // renderer 尚未定义时，图中仍保留这个未解析的端点。
  return normalizeFeatureBoundaryGraph({
    nodes: [{ id: "tools", kind: "capability" }],
    edges: [{ from: "tools", to: "renderer", type: "uses" }],
  });
}
