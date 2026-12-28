// 只信任这两个公开目录。Renderer 不提供 URL、仓库、平台或版本，也不借用网页登录会话。
const repository='https://github.com/Natsummerance/Natsum';
const site='https://ai.iphone5.cn';
const metadataLimit=2*1024*1024;
const versionPattern=/^(?:0|[1-9][0-9]{0,8})(?:\.(?:0|[1-9][0-9]{0,8})){2}$/;

export function artifactSuffix(platform,arch,portableLinux=false){
 if(platform==='darwin'&&['arm64','x64'].includes(arch))return 'macOS-'+arch+'.dmg';
 if(platform==='win32'&&arch==='x64')return 'Windows-x64-Setup.exe';
 if(platform==='linux'&&arch==='x64')return portableLinux?'linux-amd64.tar.gz':'linux-amd64.deb';
 throw Error('Unsupported Natsum update architecture');
}

function versionParts(version){
 if(typeof version!=='string'||!versionPattern.test(version))throw Error('Invalid stable Natsum version');
 return version.split('.').map(Number);
}
export function compareVersion(one,two){
 const a=versionParts(one),b=versionParts(two);
 return a[0]-b[0]||a[1]-b[1]||a[2]-b[2];
}

function release(version,suffix,bytes,sha256,githubURL,mirrorPath){
 versionParts(version);
 const name='Natsum-'+version+'-'+suffix;
 const expected=repository+'/releases/download/v'+version+'/'+name;
 if(githubURL!==expected||!Number.isSafeInteger(bytes)||bytes<=0||bytes>4*1024**3||
    typeof sha256!=='string'||!/^[a-f0-9]{64}$/.test(sha256))throw Error('Invalid release identity');
 if(mirrorPath!==undefined&&mirrorPath!=='/downloads/natsum/'+name)throw Error('Invalid mirror path');
 return Object.freeze({version,name,bytes,sha256,urls:mirrorPath?[site+mirrorPath,expected]:[expected]});
}

export function mirrorRelease(catalog,suffix){
 if(catalog?.repository_url!==repository||catalog.releases_url!==repository+'/releases'||!Array.isArray(catalog.assets))
  throw Error('Invalid Natsum repository');
 // 站点同一批可能只有部分系统已发布。必须取目标行的版本，禁止套用目录最高版本。
 const rows=catalog.assets.filter(row=>typeof row?.name==='string'&&row.name.endsWith('-'+suffix));
 if(rows.length!==1)throw Error('Missing or ambiguous target');
 const row=rows[0];
 if(row.name!=='Natsum-'+row.version+'-'+suffix||typeof row.mirror_url!=='string')throw Error('Invalid Natsum artifact');
 return release(row.version,suffix,row.bytes,row.sha256,row.github_url,row.mirror_url);
}

export function githubRelease(data,suffix){
 const tag=data?.tag_name;
 if(typeof tag!=='string'||!tag.startsWith('v')||data.draft!==false||data.prerelease!==false||
    data.html_url!==repository+'/releases/tag/'+tag||!Array.isArray(data.assets))
  throw Error('Expected a stable official release');
 const version=tag.slice(1);
 const rows=data.assets.filter(row=>row?.name==='Natsum-'+version+'-'+suffix);
 if(rows.length!==1||rows[0].state!=='uploaded'||typeof rows[0].digest!=='string'||!rows[0].digest.startsWith('sha256:'))
  throw Error('Missing or ambiguous release asset');
 const row=rows[0];
 return release(version,suffix,row.size,row.digest.slice(7),row.browser_download_url);
}

async function metadata(fetch,url){
 const response=await fetch(url,{credentials:'omit',redirect:'error',cache:'no-store',
  headers:{'User-Agent':'Natsum-Desktop-Update','Accept':'application/json'},signal:AbortSignal.timeout(10000)});
 if(!response.ok||!response.body||Number(response.headers.get('content-length'))>metadataLimit){
  await response.body?.cancel();
  throw Error('Unavailable release metadata');
 }
 let size=0;
 const chunks=[];
 for await (const part of response.body){
  size+=part.byteLength;
  if(size>metadataLimit)throw Error('Oversized release metadata');
  chunks.push(part);
 }
 return JSON.parse(Buffer.concat(chunks).toString('utf8'));
}

export async function checkRelease({current,suffix,fetch=globalThis.fetch}){
 versionParts(current);
 // 两个目录独立发布，GitHub 公共配额耗尽时仍可使用国内目录，镜像同步期间也不漏报。
 const results=await Promise.allSettled([
  metadata(fetch,site+'/api/natsum/downloads').then(data=>mirrorRelease(data,suffix)),
  metadata(fetch,'https://api.github.com/repos/Natsummerance/Natsum/releases/latest').then(data=>githubRelease(data,suffix)),
 ]);
 const rows=results.filter(r=>r.status==='fulfilled').map(r=>r.value);
 if(!rows.length)throw Error('No verified release metadata');
 if(rows.length===2&&rows[0].version===rows[1].version&&
    (rows[0].bytes!==rows[1].bytes||rows[0].sha256!==rows[1].sha256))throw Error('Conflicting release digests');
 const selected=rows.sort((a,b)=>compareVersion(b.version,a.version))[0];
 return compareVersion(selected.version,current)>0?selected:null;
}
