import {useEffect,useState} from "react";
import {SettingsGroupCard,SettingsRow} from "../../ui/src/settings/SettingsPageParts.js";
import {Input} from "../../ui/src/components/ui/input.js";
import {Button} from "../../ui/src/components/ui/button.js";
import {localValue} from "./natsum-chat.js";
import type {Runtime} from "./natsum-offline.js";

export function LocalServiceSettings({runtime}:{runtime:Runtime}) {
  const [values,setValues]=useState<Record<string,string>>();
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  useEffect(()=>{
    let active=true;
    void localValue<Record<string,string>>("services",{}).then(value=>{if(active)setValues(value);},
      reason=>{if(active)setError(reason instanceof Error?reason.message:"本地服务配置读取失败");});
    return ()=>{active=false;};
  },[]);
  return <section className="mb-6">
    <SettingsGroupCard>{[
      ["omlxBaseUrl","oMLX 地址"],["splashBaseUrl","独立 Splash 地址"],["deeksuckBaseUrl","本机 Deeksuck 地址"],
      ["omlxSettings","oMLX 设置文件"],["modelCatalog","模型清单文件"],["modelPolicy","模型参数策略文件"]
    ].map(([key,label])=><SettingsRow key={key} label={label!} control={<Input aria-label={label}
      value={values?.[key!]??""} disabled={!values || busy} placeholder="使用本机默认配置"
      onChange={event=>setValues(current=>({...current,[key!]:event.target.value}))}/>}/>)}</SettingsGroupCard>
    <div className="mt-2 flex items-center gap-2">
      <Button variant="outline" size="sm" disabled={!values || busy} onClick={async()=>{
        setBusy(true);setError("");
        try {await localValue("services",{op:"set",patch:values});await runtime.refreshModels();}
        catch(reason){setError(reason instanceof Error?reason.message:"本地服务配置未保存");}
        finally{setBusy(false);}
      }}>保存并刷新</Button>
      {error && <p role="alert" className="text-ui-sm text-destructive">{error}</p>}
    </div>
  </section>;
}

