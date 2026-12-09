// Admin publication validates with the same original schemas consumed by UI.
// Input/output travel only over owned stdin/stdout, never a network endpoint.
import {parseClientConfigResponse,parseMarketingTouchResponse,marketingDeliverySchema} from './src/upstream-client-content.mjs';
let raw='';for await(const chunk of process.stdin){raw+=chunk;if(Buffer.byteLength(raw)>1024*1024)throw Error('publication_size');}
try{
 const {kind,value}=JSON.parse(raw);
 let normalized;
 if(kind==='configs'){
  const {snapshot,refreshIntervalMs}=parseClientConfigResponse(value);
  normalized={code:0,data:{configs:{clientConfigRefreshIntervalSeconds:refreshIntervalMs/1000,
   ...(snapshot.pluginStoreOrder?{pluginStoreOrder:snapshot.pluginStoreOrder}:{}),
   ...(snapshot.zsrcUrl?{zsrc:{url:snapshot.zsrcUrl}}:{}),uiPluginRecommendations:snapshot.uiPluginRecommendations,
   ...(snapshot.draftModelMigration?{draftModelMigration:snapshot.draftModelMigration}:{}),codingPlanBoosterPack:snapshot.codingPlanBoosterPack}}};
 }
 else if(kind==='marketing'){
  const parsed=parseMarketingTouchResponse(value);if(parsed.rejectedCount)throw Error('Invalid or duplicate marketing delivery');
  normalized={code:0,data:{server_time:value.data.server_time,language:parsed.language,deliveries:value.data.deliveries.map(delivery=>marketingDeliverySchema.parse(delivery))}};
 }else if(kind==='scenes'){
  // Original ClientScenes is an interface-only contract. Keep its declared
  // structure, including nested options/items, without synthesizing entries.
  const object=v=>v&&typeof v==='object'&&!Array.isArray(v);
  const texts=v=>object(v)&&Object.values(v).every(t=>typeof t==='string');
  const item=v=>object(v)&&typeof v.id==='string'&&typeof v.type==='string'&&texts(v.contents)&&texts(v.labels)
   &&['descs','imgs','share_urls'].every(k=>v[k]===undefined||texts(v[k]))
   &&['on_finish','img'].every(k=>v[k]===undefined||v[k]===null||typeof v[k]==='string')
   &&(v.defaults===undefined||object(v.defaults)&&Object.values(v.defaults).every(rows=>Array.isArray(rows)&&rows.every(x=>typeof x==='string')));
  const option=v=>object(v)&&typeof v.id==='string'&&typeof v.type==='string'&&texts(v.contents)
   &&['prompts','templates'].every(k=>v[k]===undefined||texts(v[k]))
   &&(v.refer===undefined||typeof v.refer==='string')&&(v.items===undefined||Array.isArray(v.items)&&v.items.every(item))
   &&(v.cascades===undefined||object(v.cascades)&&Object.values(v.cascades).every(rows=>Array.isArray(rows)&&rows.every(item)));
  if(!object(value)||value.code!==0||typeof value.msg!=='string'||!Array.isArray(value.data)||!value.data.every(v=>object(v)&&typeof v.namespace==='string'&&typeof v.scene==='string'&&object(v.options)&&Object.values(v.options).every(option)))throw Error('Invalid original ClientScenes contract');
  const pick=(v,keys)=>Object.fromEntries(keys.filter(key=>v[key]!==undefined).map(key=>[key,v[key]]));
  const cleanItem=v=>pick(v,['id','type','contents','descs','labels','on_finish','img','imgs','share_urls','defaults']);
  const cleanOption=v=>({...pick(v,['id','type','contents','prompts','refer','templates']),...(v.items?{items:v.items.map(cleanItem)}:{}),...(v.cascades?{cascades:Object.fromEntries(Object.entries(v.cascades).map(([key,items])=>[key,items.map(cleanItem)]))}:{})});
  normalized={code:0,msg:value.msg,data:value.data.map(v=>({...pick(v,['namespace','scene','created_at','updated_at']),options:Object.fromEntries(Object.entries(v.options).map(([key,entry])=>[key,cleanOption(entry)]))}))};
 }else throw Error('Unknown publication kind');
 process.stdout.write(JSON.stringify({valid:true,value:normalized})+'\n');
}catch(error){process.stdout.write(JSON.stringify({valid:false,error:error.message})+'\n');process.exitCode=1;}
