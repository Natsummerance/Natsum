// JSON carries native byte results recursively; event and call envelopes share
// this codec so binary file data is never silently replaced by a text summary.
export function encodeServiceWire(value){
 if(value instanceof Uint8Array)return {__natsumBytes:Buffer.from(value).toString('base64')};
 if(value instanceof ArrayBuffer)return {__natsumBytes:Buffer.from(value).toString('base64')};
 if(Array.isArray(value))return value.map(encodeServiceWire);
 if(value&&typeof value==='object'){
  if(typeof value.toJSON==='function')return encodeServiceWire(value.toJSON());
  return Object.fromEntries(Object.entries(value).map(([key,item])=>[key,encodeServiceWire(item)]));
 }
 return value;
}
export function decodeServiceWire(value){
 if(Array.isArray(value))return value.map(decodeServiceWire);
 if(value&&typeof value==='object'){
  if(Object.keys(value).length===1&&typeof value.__natsumBytes==='string')return Uint8Array.from(Buffer.from(value.__natsumBytes,'base64'));
  return Object.fromEntries(Object.entries(value).map(([key,item])=>[key,decodeServiceWire(item)]));
 }
 return value;
}
