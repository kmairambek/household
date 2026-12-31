import type { Plugin } from "vite";
export function serviceWorker(): Plugin {
  return {
    name: "household-static-shell",
    generateBundle(_options, bundle) {
      const assets = [
        "/",
        "/icon.svg",
        "/icon-192.png",
        "/icon-512.png",
        "/manifest.webmanifest",
        ...Object.keys(bundle)
          .filter((name) => /\.(js|css|woff2?)$/.test(name))
          .map((name) => "/" + name),
      ];
      const version =
        Object.keys(bundle).find((name) => name.endsWith(".js")) || "shell";
      this.emitFile({
        type: "asset",
        fileName: "sw.js",
        source: `const CACHE=${JSON.stringify("household-shell-" + version)};const ASSETS=${JSON.stringify(assets)};self.addEventListener('install',event=>{event.waitUntil(caches.open(CACHE).then(cache=>cache.addAll(ASSETS)).then(()=>self.skipWaiting()))});self.addEventListener('activate',event=>{event.waitUntil(caches.keys().then(keys=>Promise.all(keys.filter(key=>key.startsWith('household-shell-')&&key!==CACHE).map(key=>caches.delete(key)))).then(()=>self.clients.claim()))});self.addEventListener('fetch',event=>{const request=event.request;const url=new URL(request.url);if(request.method!=='GET'||url.origin!==self.location.origin||url.pathname.startsWith('/api/')||url.pathname==='/tg'||url.pathname.startsWith('/tg/'))return;if(request.mode==='navigate'){event.respondWith(fetch(request).catch(()=>caches.open(CACHE).then(cache=>cache.match('/'))));return}if(ASSETS.includes(url.pathname))event.respondWith(caches.open(CACHE).then(cache=>cache.match(request).then(hit=>hit||fetch(request))))});`,
      });
    },
  };
}
