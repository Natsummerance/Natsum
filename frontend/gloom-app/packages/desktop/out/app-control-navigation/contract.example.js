export function registerNavigationSurface(surface) {
    surface.register("renderer-generation");
    return () => surface.unregister("renderer-generation");
}
//# sourceMappingURL=contract.example.js.map