"""App instalável (PWA): service worker, página sem internet e inscrição nos avisos do celular."""
import json

from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from .models import ConfigPush, PushInscricao

SW = """// TopCar CRM: avisos e página sem internet. Os dados do CRM nunca ficam guardados no aparelho.
const OFFLINE = '/offline/';
self.addEventListener('install', e => { e.waitUntil(caches.open('crm-offline-v1').then(c => c.add(OFFLINE))); self.skipWaiting(); });
self.addEventListener('activate', e => e.waitUntil(self.clients.claim()));
self.addEventListener('fetch', e => {
  if (e.request.mode === 'navigate') e.respondWith(fetch(e.request).catch(() => caches.match(OFFLINE)));
});
self.addEventListener('push', e => {
  let d = {}; try { d = e.data.json(); } catch (x) {}
  e.waitUntil(self.registration.showNotification(d.titulo || 'TopCar CRM', {
    body: d.corpo || '', tag: d.tag || undefined, renotify: !!d.tag, icon: '/static/captacao/icone-192.png',
    badge: '/static/captacao/favicon.png', data: {url: d.url || '/'}}));
});
self.addEventListener('notificationclick', e => {
  e.notification.close();
  const url = (e.notification.data && e.notification.data.url) || '/';
  e.waitUntil(clients.matchAll({type: 'window', includeUncontrolled: true}).then(ws => {
    for (const w of ws) { if ('focus' in w) { w.navigate(url); return w.focus(); } }
    return clients.openWindow(url);
  }));
});
"""


@never_cache
def service_worker(request):
    r = HttpResponse(SW, content_type="application/javascript")
    r["Service-Worker-Allowed"] = "/"
    return r


def offline(request):
    return render(request, "captacao/offline.html")


@login_required
@require_GET
def push_chave(request):
    return JsonResponse({"chave": ConfigPush.obter().chave_publica})


@login_required
@require_POST
def push_inscrever(request):
    try:
        d = json.loads(request.body)
        fim, chaves = str(d["endpoint"]), d["keys"]
        p256dh, auth = str(chaves["p256dh"]), str(chaves["auth"])
    except (ValueError, KeyError, TypeError):
        return JsonResponse({"erro": "Inscrição inválida."}, status=400)
    if not fim.startswith("https://"):
        return JsonResponse({"erro": "Endereço inválido."}, status=400)
    PushInscricao.objects.update_or_create(endpoint=fim, defaults={"user": request.user, "p256dh": p256dh, "auth": auth,
                                                                    "aparelho": request.META.get("HTTP_USER_AGENT", "")[:120]})
    return JsonResponse({"ok": True})


@login_required
@require_POST
def push_sair(request):
    try:
        fim = str(json.loads(request.body).get("endpoint", ""))
    except (ValueError, AttributeError):
        fim = ""
    PushInscricao.objects.filter(endpoint=fim, user=request.user).delete()
    return JsonResponse({"ok": True})
