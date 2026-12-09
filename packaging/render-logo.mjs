// Rasterize the retained, rotated SVG with the browser's SVG renderer.
import {createRequire} from "node:module";
import {readFileSync,existsSync,copyFileSync} from "node:fs";
import {resolve} from "node:path";
const root=resolve(import.meta.dirname,"..");
const icon=root+"/frontend/gloom-app/packages/ui/src/assets/natsum-app-icon.png";
if(existsSync(icon)){copyFileSync(icon,root+"/.release/logo-master.png");process.exit(0);}
const require=createRequire(root+"/frontend/gloom-app/package.json");
const {chromium}=require("playwright-core");
const browser=await chromium.launch({executablePath:process.env.NATSUM_CHROME || "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",headless:true});
try{
 const page=await browser.newPage({viewport:{width:1024,height:1024}});
 await page.setContent("<style>html,body{margin:0;background:transparent}svg{display:block;width:1024px;height:1024px}</style>"+readFileSync(root+"/frontend/gloom-app/packages/ui/src/assets/natsum-product-logo.svg","utf8"));
 await page.locator("svg").screenshot({path:root+"/.release/logo-master.png",omitBackground:true});
}finally{await browser.close();}

