// Independent public entry compiled from the existing source page and theme.
import {createRequire} from 'node:module';
import {fileURLToPath} from 'node:url';
const require=createRequire(new URL('../../frontend/gloom-app/package.json',import.meta.url));
const {build}=await import(require.resolve('vite'));
const tailwind=(await import(require.resolve('@tailwindcss/vite'))).default;
await build({configFile:false,root:fileURLToPath(new URL('./',import.meta.url)),base:'/natsum-share-assets/',plugins:[tailwind()],resolve:{alias:{'@':fileURLToPath(new URL('../../frontend/gloom-app/packages/ui/src',import.meta.url))}},build:{target:'esnext',outDir:fileURLToPath(new URL('./public-share',import.meta.url)),emptyOutDir:true,rollupOptions:{input:fileURLToPath(new URL('./share-page.html',import.meta.url))}},logLevel:'warn'});
