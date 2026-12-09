/**
 * Public package manifest and plugin display types, with no runtime exports.
 * @module @dumps/dumps-package-manifest
 */

export type {
  ClientModuleStylesheetDescriptor,
  ClientModuleStyleContext,
  ClientModuleMeta,
  ClientModuleMetaFactory,
  ClientAsyncRequireOptions,
  ClientBundleRequire,
  ClientModuleFactory,
  DumpsClientModuleManifest,
} from './client-module.ts'

export type {
  DumpsBundleManifest,
  DumpsClientManifest,
  DumpsEnginesManifest,
  DumpsManifest,
  DumpsPackageManifest,
  DumpsProfileManifest,
  LocalizedText,
  PluginLocalizedMeta,
} from './types.ts'
