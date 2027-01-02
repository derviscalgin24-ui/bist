const K="bistpro-v9",KABUK=["terminal9.html","manifest10.webmanifest","icon-192.png","icon-512.png"];
self.addEventListener("install",e=>{e.waitUntil(caches.open(K).then(c=>c.addAll(KABUK)).catch(()=>{}));self.skipWaiting()});
self.addEventListener("activate",e=>e.waitUntil(caches.keys().then(ks=>Promise.all(ks.filter(k=>k!==K).map(k=>caches.delete(k)))).then(()=>self.clients.claim())));
// once ag (guncel veri), ag yoksa onbellek (cevrimdisi): tum ayni-kaynak GET istekleri
self.addEventListener("fetch",e=>{
 const r=e.request;if(r.method!=="GET")return;const u=new URL(r.url);if(u.origin!==location.origin)return;
 e.respondWith(fetch(r).then(res=>{if(res.ok){const c=res.clone();caches.open(K).then(x=>x.put(r.url.split("?")[0],c))}return res})
  .catch(()=>caches.match(r.url.split("?")[0]).then(m=>m||caches.match(r,{ignoreSearch:true}))));
});
