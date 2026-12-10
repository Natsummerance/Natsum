// Derive transport slots from the original Accessor; business readiness remains runtime.describe's fact.
import {createRequire} from 'node:module';
import {readFile,writeFile} from 'node:fs/promises';
import {fileURLToPath} from 'node:url';
const require=createRequire(new URL('../frontend/gloom-app/package.json',import.meta.url)),ts=require('typescript');
const source=fileURLToPath(new URL('../frontend/gloom-app/packages/services/src/accessor.ts',import.meta.url));
const file=ts.createSourceFile(source,await readFile(source,'utf8'),ts.ScriptTarget.Latest,true);
const accessor=file.statements.find(node=>ts.isInterfaceDeclaration(node)&&node.name.text==='IServiceAccessor');
if(!accessor)throw Error('Original IServiceAccessor not found');
const aliases={gloomAgentService:'agent',gloomTaskService:'tasks',gloomSessionService:'session',settingService:'settings'};
const slots={};
for(const member of accessor.members){
 if(!ts.isPropertySignature(member)||!member.name||!ts.isIdentifier(member.name))throw Error('Review new Accessor member shape');
 const name=member.name.text;
 if(name==='windowProjectDirectory'){slots[name]=null;continue;}
 if(!name.endsWith('Service'))throw Error('Review non-Service aggregate '+name);
 slots[name]=aliases[name]??name.slice(0,-'Service'.length);
}
await writeFile(new URL('../frontend/gloom-app/packages/web/src/natsum-service-slots.ts',import.meta.url),
 '// Generated from packages/services/src/accessor.ts by scripts/build-service-slots.mjs.\nexport const natsumServiceSlots='+JSON.stringify(slots,null,2)+' as const;\n');
console.log(JSON.stringify({slots:Object.keys(slots).length}));
