type Status = {servers: {id:string; enabled:boolean; tools:{originalName:string; inputSchema?:{
    properties?:Record<string,{type?:string}>
  }}[]}[]; configError?:string};
type Provider = {id:string;title:string};

export function webProviderDirectory(status:Status):{search:Provider[];fetch:Provider[]} {
  if(status.configError)throw Error(status.configError);
  const directory:{search:Provider[];fetch:Provider[]}={search:[],fetch:[]};
  for(const server of status.servers){
    if(!server.enabled)continue;
    const provider={id:"mcp-"+server.id,title:server.id==="pi-web"?"Pi 网页工具":server.id+" · MCP"};
    for(const kind of ["search","fetch"] as const){
      const input=kind==="search"?"query":"url";
      if(server.tools.some(t=>t.originalName==="web_"+kind&&t.inputSchema?.properties?.[input]?.type==="string")){
        directory[kind].push(provider);
      }
    }
  }
  return directory;
}

export async function listWebProviders(){
  const {localValue}=await import("./natsum-chat.js");
  return webProviderDirectory(await localValue<Status>("mcp",{op:"status"}));
}
