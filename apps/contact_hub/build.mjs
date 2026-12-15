import {build} from 'esbuild';
await build({entryPoints:['frontend/main.js'],bundle:true,minify:true,format:'iife',
  outfile:'contact_hub/public/dist/contact-hub.js', target:['es2022'],legalComments:'linked'});
