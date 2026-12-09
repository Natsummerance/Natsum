import {useMemo} from "react";
import {useGloomIntl} from "../../ui/src/i18n/IntlProvider.js";
import {ArtifactPresetBody} from "../../ui/src/app-shell/workflow-artifacts/ArtifactPresetBody.js";
import {buildPresetLabels} from "../../ui/src/app-shell/workflow-artifacts/artifactPresentation.js";
import type {Preset} from "./natsum-workflow-store.js";

export default function PresetBoards({presets}:{presets:readonly Preset[]}){
 const {intl}=useGloomIntl();
 const labels=useMemo(()=>buildPresetLabels((d,v)=>intl.formatMessage(d,v)),[intl]);
 return <section className="space-y-4" aria-label="工作流看板" data-testid="natsum-workflow-presets">{presets.map(p=>
   <article key={p.id} className="space-y-2 rounded-lg border border-border p-3">
     <h4 className="text-ui-sm font-medium">{p.title||p.id}</h4>
     <ArtifactPresetBody artifact={{kind:p.kind,spec:p.spec}} items={p.items} labels={labels} invalidLabel="无法显示这项看板定义" missingLabel="此看板未提供显示定义"/>
   </article>
 )}</section>;
}
