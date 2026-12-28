'use strict';
// ZCode's getPluginStorageRoot joins <profile>/storage/cli + "plugins".
// Each profile links to one shared directory. Publishing the *alias* as the
// absolute cachePath makes two CLI processes continuously invalidate the
// bundled marketplace, even if they have exactly the same plugins.
//
// Scope resolution to this one CJS entry and that one join. Neither Node's
// global path module, the vendor file, nor per-session storage is changed.
const path = require('node:path');
const fs = require('node:fs');
const {registerHooks} = require('node:module');
const {pathToFileURL} = require('node:url');
const {sameLinkTarget} = require('../natsum-core/src/native-paths.mjs');
const {HOME, ZCODE_STORAGE_DIR:storage, ZCODE_DATA_BASE_DIR:profile}=process.env;
const cli=process.argv[1];
if (profile && HOME && sameLinkTarget(storage,path.join(profile,'storage')) &&
    cli && path.basename(cli)==='zcode.cjs') {
  const base=path.join(storage,'cli');
  const alias=path.join(base,'plugins');
  const shared=path.join(HOME,'plugins');
  // Python has already checked every component of the app-owned link.
  const mounted=process.platform==='win32' && process.env.NATSUM_PLUGIN_ROOT;
  const expected=mounted&&path.join(mounted,'zcode');
  const info=fs.lstatSync(shared);
  const ownDirectory=info.isDirectory() || (expected&&info.isSymbolicLink()&&
    !fs.lstatSync(mounted).isSymbolicLink()&&fs.lstatSync(expected).isDirectory()&&
    sameLinkTarget(fs.readlinkSync(shared),expected)&&
    sameLinkTarget(fs.realpathSync(shared),fs.realpathSync(expected)));
  if (!fs.lstatSync(alias).isSymbolicLink() || !sameLinkTarget(fs.readlinkSync(alias),shared) ||
      !ownDirectory || !sameLinkTarget(fs.realpathSync(alias),fs.realpathSync(shared))) {
    throw Error('ZCode plugin storage changed while the native session was opening');
  }
  const entry=pathToFileURL(fs.realpathSync(cli)).href;
  const adapter=pathToFileURL(__filename).href;
  module.exports={...path,join(...parts){
    return parts.length===2 && parts[1]==='plugins' && sameLinkTarget(parts[0],base)
      ? shared : path.join(...parts);
  }};
  registerHooks({resolve(specifier,context,next){
    if (context.parentURL===entry && (specifier==='node:path'||specifier==='path')) {
      return {url:adapter,format:'commonjs',shortCircuit:true};
    }
    return next(specifier,context);
  }});
}
