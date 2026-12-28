// Optional release-time verification. No OpenPGP dependency is shipped.
// Supply a directory with the signed upstream SHA list, bundles, detached
// signatures and Tor Browser Developers' binary WKD key (tor.key).
import {createHash} from "node:crypto";
import {createRequire} from "node:module";
import {readFile} from "node:fs/promises";
import {join, resolve} from "node:path";

const require=createRequire(import.meta.url);
const [base,pgpPath]=process.argv.slice(2);
if(!base)throw Error("Usage: node packaging/verify_tor_release.mjs DIR [path to openpgp]");
const pgp=require(pgpPath ? resolve(pgpPath) : "openpgp");
const pins=JSON.parse(await readFile(new URL("../backend/natsum-service/knowledge/tor-sources.json",import.meta.url)));
const dir=resolve(base);
const binary=async name=>new Uint8Array(await readFile(join(dir,name)));
const key=await pgp.readKey({binaryKey:await binary("tor.key")});
const trusted="EF6E286DDA85EA2A4BA7DE684E2C6E8793298290";
if(key.getFingerprint().toUpperCase()!==trusted||pins.signer!==trusted)throw Error("Unexpected Tor Browser Developers key");

async function verify(file,digest,size){
  if(!/^[A-Za-z0-9][A-Za-z0-9._-]+$/.test(file))throw Error("Invalid Tor filename");
  const bytes=await binary(file);
  if((size && bytes.length!==size)||createHash("sha256").update(bytes).digest("hex")!==digest)
    throw Error("Digest mismatch: "+file);
  const result=await pgp.verify({
    verificationKeys:key,
    message:await pgp.createMessage({binary:bytes}),
    signature:await pgp.readSignature({armoredSignature:await readFile(join(dir,file+".asc"),"utf8")}),
  });
  if(!result.signatures.length || !await result.signatures[0].verified)throw Error("Signature mismatch: "+file);
  console.log("Verified",file,result.signatures[0].keyID.toHex());
  return bytes;
}
const sums=new TextDecoder().decode(await verify("sha256sums-signed-build.txt",pins.sums));
for(const {file,size,sha256} of Object.values(pins.platforms)){
  if(!sums.split(/\r?\n/).some(line=>line.trim().split(/\s+/).join(" ")===sha256+" "+file))
    throw Error("Not in signed file list: "+file);
  await verify(file,sha256,size);
}
