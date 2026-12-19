// ReelCopy tourne sur l'ordinateur : rien n'est mis en cache, ce fichier permet juste l'installation comme une appli.
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", e => e.waitUntil(self.clients.claim()));
self.addEventListener("fetch", () => { });
