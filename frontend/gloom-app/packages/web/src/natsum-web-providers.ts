type ToolSchema={properties?:Record<string,{type?:string}>};
export type NativeWebStatus={installed:boolean;tools:{name:string;inputSchema?:ToolSchema}[];actors:{executor:string;connected:boolean}[]};
type Status = {servers: {id:string; enabled:boolean; tools:{originalName:string; inputSchema?:{
    properties?:Record<string,{type?:string}>
  }}[]}[]; configError?:string;nativeWeb?:NativeWebStatus};
type Provider = {id:string;title:string};

export function webProviderDirectory(status:Status):{search:Provider[];fetch:Provider[]} {
  if(status.configError&&!status.nativeWeb?.installed)throw Error(status.configError);
  const directory:{search:Provider[];fetch:Provider[]}={search:[],fetch:[]};
  if(status.nativeWeb?.installed){
    const native=status.nativeWeb;
    const provider={id:"native-pi-web",title:"Pi 内置网页工具 · "+(native.actors.some(actor=>actor.connected)?"已连接":"按需可用")};
    for(const kind of ["search","fetch"] as const){
      const input=kind==="search"?"query":"url";
      if(native.tools.some(tool=>tool.name==="web_"+kind&&tool.inputSchema?.properties?.[input]?.type==="string"))directory[kind].push(provider);
    }
  }
  for(const server of status.configError?[]:status.servers){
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
