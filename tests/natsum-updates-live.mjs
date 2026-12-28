// Explicit post-publish check only. Two public metadata requests, no account,
// binary transfer, app startup, installer execution, or writes to the machine.
import assert from 'node:assert/strict';
import {readFile,stat} from 'node:fs/promises';
import {join} from 'node:path';
import {artifactSuffix,checkRelease,compareVersion,githubRelease,mirrorRelease} from '../backend/natsum-electron/update-feed.mjs';

const [directory,current,expected]=process.argv.slice(2);
if(!directory||!current||!expected)throw Error('Usage: node tests/natsum-updates-live.mjs .release/artifacts 0.2.18 0.2.19');
assert.ok(compareVersion(expected,current)>0);
const assets=[['darwin','arm64'],['win32','x64'],['linux','x64']];
if(compareVersion(expected,'0.2.19')>=0)assets.push(['darwin','x64'],['linux','x64',true]);
const manifest=(await readFile(join(directory,'SHA256SUMS.txt'),'utf8')).split(/\r?\n/).map(line=>line.trim().split(/\s+/));
const feeds=new Map();
async function fetchOnce(url,options){
 const host=new URL(url).hostname;
 if(!feeds.has(host))feeds.set(host,(async()=>{
  const result=await fetch(url,options);
  console.log(host,result.status);
  if(!result.ok){await result.body?.cancel();return {status:result.status};}
  const body=[];
  let received=0;
  for await(const part of result.body){
   received+=part.byteLength;
   assert.ok(received<=2*1024**2,'Unexpected metadata size');
   body.push(part);
  }
  return {status:result.status,bytes:Buffer.concat(body)};
 })());
 const {bytes,status}=await feeds.get(host);
 return new Response(bytes,{status});
}
for(const target of assets){
 const suffix=artifactSuffix(...target);
 const result=await checkRelease({current,suffix,fetch:fetchOnce});
 const name='Natsum-'+expected+'-'+suffix;
 assert.equal(result?.name,name,'Public update selection');
 assert.equal(result.bytes,(await stat(join(directory,name))).size,name);
 assert.deepEqual(manifest.filter(row=>row.at(-1)===name),[[result.sha256,name]],'Local SHA256SUMS.txt mismatch for '+name);
 const site=await feeds.get('ai.iphone5.cn');
 assert.equal(site.status,200,'DeekSuck public release metadata unavailable');
 assert.deepEqual(mirrorRelease(JSON.parse(site.bytes),suffix),result,'Domestic mirror is not current');
 const upstream=await feeds.get('api.github.com').catch(()=>null);
 if(upstream?.status===200){
  const github=githubRelease(JSON.parse(upstream.bytes),suffix);
  assert.equal(github.name,result.name);assert.equal(github.sha256,result.sha256);assert.equal(github.bytes,result.bytes);
 }
 assert.equal(await checkRelease({current:expected,suffix,fetch:fetchOnce}),null);
 console.log(current+' → '+name,'matched, same version ignored');
}
