const K="bistpro-v4",KABUK=["analiz.html","manifest.webmanifest","icon-192.png","icon-512.png"];
self.addEventListener("install",e=>{e.waitUntil(caches.open(K).then(c=>c.addAll(KABUK)));self.skipWaiting()});
self.addEventListener("activate",e=>e.waitUntil(caches.keys().then(ks=>Promise.all(ks.filter(k=>k!==K).map(k=>caches.delete(k))))));
self.addEventListener("fetch",e=>{
 const u=new URL(e.request.url);if(u.origin!==location.origin)return;
 if(u.pathname.endsWith("analiz.json")){ // veri: once ag, olmazsa onbellek
  e.respondWith(fetch(e.request).then(r=>{const c=r.clone();caches.open(K).then(x=>x.put("analiz.json",c));return r}).catch(()=>caches.match("analiz.json")));return}
 e.respondWith(caches.match(e.request).then(r=>r||fetch(e.request)));
});
