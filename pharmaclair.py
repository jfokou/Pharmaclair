"""
PharmaClair — Enterprise SaaS Multi-Tenant & Offline-First PWA Server.
Architecture modulaire : schema.py, security.py, platform_saas.py, pharmacy_ops.py, seed_enterprise.py.
Zéro dépendance externe (Python 3.11+ Standard Library uniquement).
"""
import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

import schema
import security
import platform_saas
import pharmacy_ops
import seed_enterprise

APP_VERSION = "3.3.0-Officine"
DEMO_MODE = os.environ.get("DEMO_MODE", "false").lower() in ("1", "true", "yes")

def _get_git_commit():
    sha = os.environ.get("RAILWAY_GIT_COMMIT_SHA", "")
    if sha:
        return sha[:7]
    try:
        return subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], stderr=subprocess.DEVNULL).decode().strip()
    except Exception:
        return "local"

BUILD_COMMIT = _get_git_commit()

PWA_MANIFEST = json.dumps({
    "name": "PharmaClair — Enterprise SaaS & Officine",
    "short_name": "PharmaClair",
    "start_url": "/",
    "display": "standalone",
    "background_color": "#0f172a",
    "theme_color": "#059669",
    "orientation": "any",
    "description": "Plateforme SaaS Officinale Multi-Tenant & Point de Vente Offline-First",
    "icons": [
        {"src": "/icons/icon-192.svg", "sizes": "192x192", "type": "image/svg+xml"},
        {"src": "/icons/icon-512.svg", "sizes": "512x512", "type": "image/svg+xml"}
    ]
}, indent=2)

PWA_ICON_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512" width="512" height="512">
  <rect width="512" height="512" rx="100" fill="#059669"/>
  <circle cx="256" cy="256" r="190" fill="#047857"/>
  <rect x="216" y="116" width="80" height="280" rx="20" fill="#ffffff"/>
  <rect x="116" y="216" width="280" height="80" rx="20" fill="#ffffff"/>
</svg>"""

SERVICE_WORKER_JS = """const CACHE_NAME = 'pharmaclair-enterprise-v14';
const ASSETS = ['/', '/index.html', '/workspace', '/platform-admin', '/manifest.webmanifest', '/icons/icon-192.svg', '/icons/icon-512.svg'];

self.addEventListener('install', (e) => {
  e.waitUntil(caches.open(CACHE_NAME).then((c) => c.addAll(ASSETS)));
  self.skipWaiting();
});

self.addEventListener('activate', (e) => {
  e.waitUntil(caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)))));
  self.clients.claim();
});

self.addEventListener('fetch', (e) => {
  const url = new URL(e.request.url);
  if (e.request.mode === 'navigate' || url.pathname === '/' || url.pathname === '/workspace' || url.pathname === '/platform-admin') {
    e.respondWith(
      fetch(e.request).then((res) => {
        const clone = res.clone();
        caches.open(CACHE_NAME).then((c) => c.put(e.request, clone));
        return res;
      }).catch(() => caches.match('/'))
    );
    return;
  }
  if (url.pathname.startsWith('/icons/') || url.pathname.endsWith('.webmanifest')) {
    event.respondWith(caches.match(e.request).then((c) => c || fetch(e.request)));
    return;
  }
  e.respondWith(fetch(e.request));
});
"""

HTML_PAGE = """<!DOCTYPE html>
<html lang="fr">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
  <meta name="theme-color" content="#059669">
  <link rel="manifest" href="/manifest.webmanifest">
  <link rel="icon" href="/icons/icon-192.svg" type="image/svg+xml">
  <title>PharmaClair — Enterprise SaaS</title>
  <style>
    :root {
      --primary: #059669; --primary-dark: #047857; --primary-light: #ecfdf5;
      --secondary: #0284c7; --secondary-light: #f0f9ff;
      --accent: #d97706; --accent-light: #fef3c7;
      --danger: #dc2626; --danger-light: #fef2f2;
      --bg: #f8fafc; --card: #ffffff; --text: #0f172a; --text-muted: #64748b;
      --border: #e2e8f0; --sidebar-w: 265px;
      --shadow-sm: 0 1px 2px 0 rgb(0 0 0 / 0.05);
      --shadow: 0 4px 6px -1px rgb(0 0 0 / 0.08);
    }
    * { box-sizing: border-box; margin: 0; padding: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }
    body { background: var(--bg); color: var(--text); min-height: 100vh; display: flex; flex-direction: column; }
    
    .topbar {
      height: 60px; background: white; border-bottom: 1px solid var(--border);
      display: flex; align-items: center; justify-content: space-between; padding: 0 1.25rem;
      position: sticky; top: 0; z-index: 50; box-shadow: var(--shadow-sm);
    }
    .topbar-left { display: flex; align-items: center; gap: 0.75rem; }
    .brand-logo { width: 32px; height: 32px; border-radius: 8px; }
    .brand-title { font-size: 1.15rem; font-weight: 800; color: var(--primary-dark); }
    .brand-sub { font-size: 0.82rem; font-weight: 600; color: var(--text-muted); padding-left: 0.6rem; border-left: 2px solid var(--border); }
    .topbar-right { display: flex; align-items: center; gap: 0.65rem; }
    
    .status-pill { display: inline-flex; align-items: center; gap: 0.4rem; padding: 0.25rem 0.7rem; border-radius: 9999px; font-size: 0.78rem; font-weight: 600; }
    .status-pill.online { background: #dcfce7; color: #15803d; }
    .status-pill.offline { background: #ffedd5; color: #c2410c; }
    .status-dot { width: 8px; height: 8px; border-radius: 50%; background: currentColor; }
    
    .app-layout { display: flex; flex: 1; height: calc(100vh - 60px); overflow: hidden; }
    .sidebar { width: var(--sidebar-w); background: white; border-right: 1px solid var(--border); overflow-y: auto; padding: 1rem 0.75rem; flex-shrink: 0; }
    .nav-section { font-size: 0.7rem; font-weight: 700; text-transform: uppercase; letter-spacing: 0.05em; color: #94a3b8; margin: 1.1rem 0.5rem 0.35rem; }
    .nav-section:first-child { margin-top: 0.2rem; }
    .nav-btn {
      display: flex; align-items: center; gap: 0.7rem; padding: 0.58rem 0.75rem;
      border: none; background: transparent; border-radius: 8px; color: #475569;
      font-size: 0.87rem; font-weight: 500; cursor: pointer; text-align: left; width: 100%;
    }
    .nav-btn:hover { background: #f8fafc; color: var(--text); }
    .nav-btn.active { background: var(--primary-light); color: var(--primary-dark); font-weight: 600; }
    
    .content-area { flex: 1; padding: 1.5rem; overflow-y: auto; }
    .content-container { max-width: 1380px; margin: 0 auto; }
    
    .card { background: white; border: 1px solid var(--border); border-radius: 12px; padding: 1.5rem; box-shadow: var(--shadow-sm); margin-bottom: 1.5rem; }
    .card-title { font-size: 1.12rem; font-weight: 700; margin-bottom: 1.2rem; display: flex; align-items: center; justify-content: space-between; }
    
    .kpi-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 1rem; margin-bottom: 1.5rem; }
    .kpi-card { background: white; border: 1px solid var(--border); border-radius: 12px; padding: 1.25rem; box-shadow: var(--shadow-sm); border-top: 4px solid var(--primary); }
    .kpi-card.sec { border-top-color: var(--secondary); }
    .kpi-card.acc { border-top-color: var(--accent); }
    .kpi-card.dng { border-top-color: var(--danger); }
    .kpi-label { font-size: 0.78rem; text-transform: uppercase; color: var(--text-muted); font-weight: 600; }
    .kpi-val { font-size: 1.65rem; font-weight: 800; margin-top: 0.35rem; }
    .kpi-sub { font-size: 0.75rem; color: var(--text-muted); margin-top: 0.25rem; }
    
    table { width: 100%; border-collapse: collapse; font-size: 0.88rem; }
    th { background: #f8fafc; text-align: left; padding: 0.75rem 1rem; color: var(--text-muted); font-weight: 600; border-bottom: 1px solid var(--border); }
    td { padding: 0.75rem 1rem; border-bottom: 1px solid var(--border); }
    
    .badge { display: inline-flex; align-items: center; padding: 0.2rem 0.55rem; border-radius: 9999px; font-size: 0.75rem; font-weight: 600; }
    .badge-success { background: #dcfce7; color: #166534; }
    .badge-warning { background: var(--accent-light); color: #92400e; }
    .badge-danger { background: var(--danger-light); color: #991b1b; }
    .badge-info { background: var(--secondary-light); color: #075985; }
    
    input, select, button, textarea { font-size: 0.9rem; border-radius: 8px; }
    input, select, textarea { border: 1px solid var(--border); padding: 0.6rem 0.85rem; width: 100%; outline: none; background: white; }
    .btn { border: none; padding: 0.6rem 1rem; font-weight: 600; cursor: pointer; border-radius: 8px; display: inline-flex; align-items: center; justify-content: center; gap: 0.45rem; }
    .btn-primary { background: var(--primary); color: white; }
    .btn-secondary { background: #e2e8f0; color: #334155; }
    .btn-danger { background: var(--danger); color: white; }
    .btn-sm { padding: 0.35rem 0.65rem; font-size: 0.8rem; }
    
    .pos-grid { display: grid; grid-template-columns: 1fr 390px; gap: 1.5rem; }
    .chart-bars { display: flex; align-items: flex-end; gap: 1rem; height: 180px; padding: 1rem 0; border-bottom: 1px solid var(--border); }
    .chart-bar-col { flex: 1; display: flex; flex-direction: column; align-items: center; gap: 0.4rem; height: 100%; justify-content: flex-end; }
    .chart-bar { width: 100%; max-width: 55px; background: linear-gradient(180deg, #3b82f6 0%, #60a5fa 100%); border-radius: 8px 8px 0 0; transition: height 0.3s ease; }
    
    .modal-overlay { position: fixed; top: 0; left: 0; right: 0; bottom: 0; background: rgba(15, 23, 42, 0.65); display: flex; align-items: center; justify-content: center; z-index: 1000; }
    .login-container { max-width: 440px; width: 92vw; background: white; padding: 2.25rem; border-radius: 16px; box-shadow: var(--shadow); }
    .demo-pill { cursor: pointer; display: inline-block; margin: 0.25rem; padding: 0.35rem 0.6rem; background: #e2e8f0; border-radius: 6px; font-weight: 600; font-size: 0.78rem; }
    
    /* Mobile Owner View */
    .mobile-owner-app { display: none; max-width: 480px; margin: 0 auto; min-height: 100vh; background: #f8fafc; padding-bottom: 75px; flex-direction: column; }
    .mobile-hero-card { background: linear-gradient(135deg, #059669 0%, #047857 100%); color: white; border-radius: 16px; margin: 0 1.25rem 1rem; padding: 1.5rem; }
    .mobile-metric-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 0.85rem; margin: 0 1.25rem 1.25rem; }
    .mobile-metric-card { background: white; border-radius: 12px; padding: 1.1rem; border: 1px solid var(--border); }
    .mobile-bottom-nav { position: fixed; bottom: 0; left: 0; right: 0; height: 65px; background: white; border-top: 1px solid var(--border); display: flex; justify-content: space-around; align-items: center; z-index: 100; max-width: 480px; margin: 0 auto; }
    .receipt-paper { background: white; width: 380px; max-width: 94vw; border-radius: 12px; padding: 1.75rem; font-family: 'Courier New', monospace; font-size: 0.85rem; }
    .receipt-paper.format-58mm { width: 280px; font-size: 0.75rem; padding: 1.1rem; }
    @media print { body * { visibility: hidden; } .receipt-paper, .receipt-paper * { visibility: visible; } .receipt-paper { position: absolute; left: 0; top: 0; width: 100%; } .no-print { display: none !important; } }
  </style>
</head>
<body>
  <header class="topbar">
    <div class="topbar-left">
      <svg class="brand-logo" viewBox="0 0 512 512"><rect width="512" height="512" rx="100" fill="#059669"/><rect x="216" y="116" width="80" height="280" rx="20" fill="#fff"/><rect x="116" y="216" width="280" height="80" rx="20" fill="#fff"/></svg>
      <div class="brand-title" id="brand-env-title">PharmaClair</div>
      <div class="brand-sub" id="topbar-org-name">Gestion d'Officine</div>
    </div>
    <div class="topbar-right">
      <div class="status-pill online" id="sync-pill"><div class="status-dot"></div><span id="sync-txt">En ligne</span></div>
      <button class="btn btn-secondary btn-sm" onclick="toggleLang()" id="lang-btn">FR / EN</button>
      <button class="btn btn-secondary btn-sm" id="btn-mobile-switch" onclick="toggleMobileOwner()" style="display:none; background:var(--primary-light); color:var(--primary-dark);">📱 Vue Mobile</button>
      <span id="topbar-user" style="font-size:0.85rem; font-weight:600;"></span>
      <button id="btn-logout" class="btn btn-secondary btn-sm" style="display:none;" onclick="logout()">Déconnexion</button>
    </div>
  </header>

  <div class="app-layout" id="desktop-layout">
    <aside class="sidebar" id="sidebar-nav"></aside>
    <main class="content-area">
      <div class="content-container" id="main-content"></div>
    </main>
  </div>

  <!-- MOBILE OWNER APP (375px-ready) -->
  <div class="mobile-owner-app" id="mobile-owner-view">
    <div style="padding:1.25rem; display:flex; justify-content:space-between; align-items:center;">
      <div>
        <div style="font-size:0.85rem; color:var(--text-muted);">Bonjour, Docteur</div>
        <div style="font-size:1.3rem; font-weight:800;" id="mob-ph-name">Votre pharmacie</div>
      </div>
      <button class="btn btn-secondary btn-sm" onclick="toggleMobileOwner()">💻 Bureau</button>
    </div>
    <div class="mobile-hero-card">
      <div style="font-size:0.88rem; opacity:0.9;">Ventes aujourd'hui</div>
      <div style="font-size:2.1rem; font-weight:900; margin:0.4rem 0;" id="mob-sales">0 FCFA</div>
      <div style="font-size:0.85rem;" id="mob-trend">+0 % par rapport à hier</div>
    </div>
    <div class="mobile-metric-grid">
      <div class="mobile-metric-card"><div class="kpi-label">Marge brute</div><div style="font-size:1.25rem; font-weight:800; margin-top:0.3rem;" id="mob-profit">0 FCFA</div></div>
      <div class="mobile-metric-card"><div class="kpi-label">Transactions</div><div style="font-size:1.25rem; font-weight:800; margin-top:0.3rem;" id="mob-tx">0</div></div>
      <div class="mobile-metric-card"><div class="kpi-label">Employés actifs</div><div style="font-size:1.25rem; font-weight:800; margin-top:0.3rem;" id="mob-emp">0 / 0</div></div>
      <div class="mobile-metric-card"><div class="kpi-label">Écarts de caisse</div><div style="font-size:1.25rem; font-weight:800; margin-top:0.3rem;" id="mob-diff">0 FCFA</div></div>
    </div>
    <div style="margin:0 1.25rem;">
      <div style="font-weight:700; margin-bottom:0.65rem;">Alertes en direct (cliquer pour ouvrir)</div>
      <div class="card" style="padding:1rem; margin-bottom:0.65rem; cursor:pointer;" id="mob-alert-low" onclick="toggleMobileOwner(); loadInventoryView();">⚠️ 0 produits en stock faible</div>
      <div class="card" style="padding:1rem; margin-bottom:1rem; cursor:pointer;" id="mob-alert-exp" onclick="toggleMobileOwner(); loadExpiringModule('90');">⏳ 0 lots à péremption imminente</div>

      <div style="font-weight:700; margin-bottom:0.65rem;">Approbations en attente</div>
      <div id="mob-approvals-box" style="margin-bottom:1rem;"></div>

      <div style="font-weight:700; margin-bottom:0.65rem;">Top 5 ventes du jour</div>
      <div id="mob-top5-box" class="card" style="padding:1rem;"></div>
    </div>
  </div>

  <!-- LOGIN MODAL -->
  <div id="login-modal" class="modal-overlay" style="display:none;">
    <div class="login-container">
      <h2 style="text-align:center; margin-bottom:0.5rem;">PharmaClair</h2>
      <p style="text-align:center; font-size:0.88rem; color:var(--text-muted); margin-bottom:1.5rem;">Moins de périmés. Une caisse sous contrôle. Votre officine dans votre poche.</p>
      <form onsubmit="handleLogin(event)">
        <div style="margin-bottom:1rem;"><label style="font-size:0.8rem; font-weight:600;">Identifiant</label><input type="text" id="l-user" required></div>
        <div style="margin-bottom:1rem;"><label style="font-size:0.8rem; font-weight:600;">Mot de passe</label><input type="password" id="l-pass" required></div>
        <div id="login-error-box" style="display:none; background:#fef2f2; border:1px solid #fecaca; color:#991b1b; padding:0.6rem 0.8rem; border-radius:8px; font-size:0.84rem; margin-bottom:1rem;"></div>
        <button type="submit" class="btn btn-primary" style="width:100%;">Se Connecter</button>
      </form>
      <!--DEMO_ACCOUNTS-->
    </div>
  </div>

  <!-- TOAST & INFO MODAL (Remplace tout alert/prompt natif) -->
  <div id="app-toast" style="display:none; position:fixed; bottom:1.5rem; right:1.5rem; z-index:2000; padding:0.85rem 1.25rem; border-radius:10px; font-weight:600; font-size:0.9rem; box-shadow:0 10px 15px -3px rgb(0 0 0 / 0.15); max-width:420px;"></div>
  <div id="info-modal" class="modal-overlay" style="display:none;">
    <div class="login-container" style="max-width:540px; max-height:85vh; overflow-y:auto;">
      <h3 id="im-title" style="margin-bottom:0.75rem;">Information</h3>
      <div id="im-body" style="font-size:0.9rem; line-height:1.5; white-space:pre-line; margin-bottom:1.25rem;"></div>
      <button class="btn btn-primary" style="width:100%;" onclick="document.getElementById('info-modal').style.display='none'">Fermer</button>
    </div>
  </div>

  <!-- RECEIPT MODAL -->
  <div id="receipt-modal" class="modal-overlay" style="display:none;">
    <div class="receipt-paper" id="receipt-box">
      <div id="receipt-body"></div>
      <div style="display:flex; gap:0.5rem; margin-top:1.25rem;" class="no-print">
        <button class="btn btn-primary" style="flex:1;" onclick="window.print()">Imprimer</button>
        <button class="btn btn-secondary" onclick="document.getElementById('receipt-modal').style.display='none'">Fermer</button>
      </div>
    </div>
  </div>

  <script>
    if ('serviceWorker' in navigator) {
      window.addEventListener('load', () => navigator.serviceWorker.register('/sw.js').catch(() => {}));
    }

    let CURRENT_USER = null;
    let LANG = 'fr';
    let CART = [];
    let DRUGS = [];
    let PAY_METHOD = 'cash';

    const PharmaLocalDB = {
      db: null,
      init() {
        return new Promise((res) => {
          const r = indexedDB.open('PharmaClairEnterpriseDB', 1);
          r.onupgradeneeded = (e) => {
            const d = e.target.result;
            if (!d.objectStoreNames.contains('drugs')) d.createObjectStore('drugs', { keyPath: 'id' });
            if (!d.objectStoreNames.contains('outbox')) d.createObjectStore('outbox', { keyPath: 'event_id' });
          };
          r.onsuccess = (e) => { this.db = e.target.result; res(this.db); };
          r.onerror = () => res(null);
        });
      },
      async saveDrugs(drugs) {
        if (!this.db) await this.init();
        if (!this.db) return;
        const tx = this.db.transaction('drugs', 'readwrite');
        tx.objectStore('drugs').clear();
        drugs.forEach(d => tx.objectStore('drugs').put(d));
      },
      async getDrugs() {
        if (!this.db) await this.init();
        if (!this.db) return [];
        return new Promise(res => {
          const req = this.db.transaction('drugs', 'readonly').objectStore('drugs').getAll();
          req.onsuccess = () => res(req.result || []);
          req.onerror = () => res([]);
        });
      },
      async queueOutbox(ev) {
        if (!this.db) await this.init();
        if (!this.db) return;
        const tx = this.db.transaction('outbox', 'readwrite');
        tx.objectStore('outbox').put(ev);
      },
      async getOutbox() {
        if (!this.db) await this.init();
        if (!this.db) return [];
        return new Promise(res => {
          const req = this.db.transaction('outbox', 'readonly').objectStore('outbox').getAll();
          req.onsuccess = () => res(req.result || []);
        });
      },
      async clearOutbox(ids) {
        if (!this.db) await this.init();
        const tx = this.db.transaction('outbox', 'readwrite');
        ids.forEach(id => tx.objectStore('outbox').delete(id));
      }
    };

    let CSRF_TOKEN = sessionStorage.getItem('pc_csrf') || '';

    function showToast(msg, type='info') {
      const el = document.getElementById('app-toast');
      if (!el) return;
      el.style.display = 'block';
      el.style.background = type === 'error' ? '#fef2f2' : (type === 'success' ? '#ecfdf5' : '#eff6ff');
      el.style.color = type === 'error' ? '#991b1b' : (type === 'success' ? '#065f46' : '#1e40af');
      el.style.border = '1px solid ' + (type === 'error' ? '#fecaca' : (type === 'success' ? '#a7f3d0' : '#bfdbfe'));
      el.innerText = msg;
      clearTimeout(window._toastTimer);
      window._toastTimer = setTimeout(() => { el.style.display = 'none'; }, 4500);
    }

    function showModalInfo(title, bodyText) {
      document.getElementById('im-title').innerText = title;
      document.getElementById('im-body').style.whiteSpace = 'pre-line';
      document.getElementById('im-body').innerText = bodyText;
      document.getElementById('info-modal').style.display = 'flex';
    }
    function showModalHtml(title, htmlStr) {
      document.getElementById('im-title').innerText = title;
      document.getElementById('im-body').style.whiteSpace = 'normal';
      document.getElementById('im-body').innerHTML = htmlStr;
      document.getElementById('info-modal').style.display = 'flex';
    }

    window.addEventListener('unhandledrejection', (ev) => {
      if (ev && ev.reason && ev.reason._handledByApi) ev.preventDefault();
    });

    async function api(path, method='GET', body=null) {
      const headers = { 'Content-Type': 'application/json' };
      if (CSRF_TOKEN && method !== 'GET') headers['X-CSRF-Token'] = CSRF_TOKEN;
      const ctrl = new AbortController();
      const timer = setTimeout(() => ctrl.abort(), 15000);
      let res;
      try {
        res = await fetch(path, {
          method, headers, credentials: 'same-origin',
          body: body ? JSON.stringify(body) : null,
          signal: ctrl.signal
        });
      } catch (netErr) {
        clearTimeout(timer);
        const msg = netErr.name === 'AbortError'
          ? 'Délai serveur dépassé (15 s). Veuillez réessayer.'
          : 'Connexion au serveur perdue — nouvelle tentative possible.';
        showToast(msg, 'error');
        const mc = document.getElementById('main-content');
        if (mc && path !== '/me' && method === 'GET') {
          mc.innerHTML = `<div class="card" style="text-align:center; padding:2rem;">
            <div style="font-size:1.1rem; font-weight:700; color:#b91c1c; margin-bottom:0.5rem;">⚠️ ${msg}</div>
            <p style="color:var(--text-muted); font-size:0.9rem; margin-bottom:1rem;">Requête : <code>${path}</code></p>
            <button class="btn btn-primary" onclick="location.reload()">Réessayer</button>
          </div>`;
        }
        const e = new Error(msg);
        e._handledByApi = true;
        throw e;
      } finally {
        clearTimeout(timer);
      }
      if (res.status === 401 || res.status === 403) {
        const err = await res.json().catch(() => ({ error: 'Accès refusé' }));
        const msg = err.error || "Vous n'avez pas accès à cette section.";
        if (msg.toLowerCase().includes('session')) {
          CSRF_TOKEN = '';
          sessionStorage.removeItem('pc_csrf');
          showLogin();
        } else {
          showToast(msg, 'error');
        }
        const e = new Error(msg);
        e._handledByApi = true;
        throw e;
      }
      if (!res.ok) {
        const err = await res.json().catch(() => ({ error: res.statusText }));
        const msg = err.error || 'Erreur serveur';
        showToast(msg, 'error');
        const e = new Error(msg);
        e._handledByApi = true;
        throw e;
      }
      return await res.json();
    }

    function showLogin() {
      const btnOut = document.getElementById('btn-logout');
      if (btnOut) btnOut.style.display = 'none';
      document.getElementById('login-modal').style.display = 'flex';
    }
    function fillL(u, p) { document.getElementById('l-user').value = u; document.getElementById('l-pass').value = p; }
    async function handleLogin(e) {
      e.preventDefault();
      const errBox = document.getElementById('login-error-box');
      errBox.style.display = 'none';
      try {
        const res = await fetch('/login', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          credentials: 'same-origin',
          body: JSON.stringify({ username: document.getElementById('l-user').value, password: document.getElementById('l-pass').value })
        });
        const data = await res.json().catch(() => ({ error: 'Erreur de connexion.' }));
        if (!res.ok) {
          errBox.innerText = data.error || 'Identifiant ou mot de passe incorrect.';
          errBox.style.display = 'block';
          return;
        }
        CSRF_TOKEN = data.csrf_token || '';
        sessionStorage.setItem('pc_csrf', CSRF_TOKEN);
        document.getElementById('login-modal').style.display = 'none';
        const btnOut = document.getElementById('btn-logout');
        if (btnOut) btnOut.style.display = 'inline-flex';
        await initSession();
      } catch (err) {
        errBox.innerText = 'Impossible de contacter le serveur.';
        errBox.style.display = 'block';
      }
    }
    async function logout() {
      try { await api('/logout', 'POST'); } catch (e) {}
      CSRF_TOKEN = '';
      sessionStorage.removeItem('pc_csrf');
      location.reload();
    }
    function toggleLang() { LANG = LANG === 'fr' ? 'en' : 'fr'; initSession(); }

    const TR_ROLE = {
      owner: 'Titulaire', cashier: 'Caissier', stock: 'Magasinier', accountant: 'Comptable',
      pharmacist: 'Pharmacien', branch_manager: 'Chef de succursale', auditor: 'Auditeur',
      superadmin: 'Super Admin', sales_rep: 'Commercial', support: 'Support'
    };
    const TR_STATUS = {
      accepted: 'Validée', partial: 'Partiellement délivrée', draft: 'Brouillon', pending: 'À faire',
      completed: 'Terminée', approved: 'Approuvée', rejected: 'Rejetée', returned: 'Renvoyée',
      high: 'Haute', normal: 'Normale', low: 'Basse', active: 'Actif', overdue: 'En retard',
      trial: 'Essai', ok: 'OK', blocked: 'Bloqué', damaged: 'Endommagé', expired: 'Périmé',
      critical: 'Critique', warning: 'À surveiller', open: 'Ouverte', closed: 'Fermée'
    };
    function trRole(r) { return TR_ROLE[r] || r; }
    function trStatus(s) { return TR_STATUS[s] || s; }
    function fmtDateFR(iso) {
      if (!iso) return '-';
      const s = String(iso);
      if (s.includes('T')) {
        const d = s.slice(0, 10).split('-');
        const t = s.slice(11, 16);
        return d.length === 3 ? `${d[2]}/${d[1]}/${d[0]} à ${t}` : s;
      }
      const d = s.slice(0, 10).split('-');
      return d.length === 3 ? `${d[2]}/${d[1]}/${d[0]}` : s;
    }

    document.addEventListener('click', (e) => {
      const btn = e.target.closest('.nav-btn');
      if (btn && btn.parentElement && btn.parentElement.id === 'sidebar-nav') {
        document.querySelectorAll('#sidebar-nav .nav-btn').forEach(b => b.classList.remove('active'));
        btn.classList.add('active');
      }
    });

    async function initSession() {
      try { localStorage.removeItem('token'); } catch (e) {}
      try {
        CURRENT_USER = await api('/me');
        const btnOut = document.getElementById('btn-logout');
        if (btnOut) btnOut.style.display = 'inline-flex';
        const dispName = CURRENT_USER.full_name || CURRENT_USER.username;
        document.getElementById('topbar-user').innerText = `${dispName} — ${trRole(CURRENT_USER.role)}`;
        if (['superadmin', 'sales_rep', 'support'].includes(CURRENT_USER.role)) {
          setupPlatformAdminUI();
        } else {
          await setupPharmacyWorkspaceUI();
        }
      } catch (e) { showLogin(); }
    }

    // =========================================================================
    // A. ENVIRONNEMENT ADMINISTRATION PLATEFORME (/platform-admin)
    // =========================================================================
    function setupPlatformAdminUI() {
      document.getElementById('brand-env-title').innerText = 'PharmaClair Admin';
      document.getElementById('topbar-org-name').innerText = 'Platform management';
      document.getElementById('btn-mobile-switch').style.display = 'none';
      const btnOut = document.getElementById('btn-logout');
      if (btnOut) btnOut.style.display = 'inline-flex';

      const nav = document.getElementById('sidebar-nav');
      nav.innerHTML = `
        <div class="nav-section">PLATEFORME SAAS</div>
        ${CURRENT_USER.role === 'superadmin' ? `<button class="nav-btn active" onclick="loadPlatformDashboard()">Business Overview</button>` : ''}
        ${CURRENT_USER.role === 'superadmin' ? `<button class="nav-btn" onclick="loadOnboardingForm()">Nouvelle Pharmacie (Onboarding)</button>` : ''}
        ${CURRENT_USER.role === 'superadmin' ? `<button class="nav-btn" onclick="loadPlansView()">Plans & Tarification</button>` : ''}
        <div class="nav-section">COMMERCIAL & SUPPORT</div>
        ${['superadmin','sales_rep'].includes(CURRENT_USER.role) ? `<button class="nav-btn" onclick="loadCRMView()">CRM Commercial & Prospects</button>` : ''}
        ${['superadmin','support'].includes(CURRENT_USER.role) ? `<button class="nav-btn" onclick="loadSupportView()">Support Client (Sans PII)</button>` : ''}
      `;
      if (CURRENT_USER.role === 'superadmin') loadPlatformDashboard();
      else if (CURRENT_USER.role === 'sales_rep') loadCRMView();
      else loadSupportView();
    }

    async function loadPlatformDashboard() {
      const d = await api('/api/platform/dashboard');
      const maxMrr = Math.max(...d.monthly_revenue_chart.map(m => m.amount), 1);
      const barsHtml = d.monthly_revenue_chart.map(m => `
        <div class="chart-bar-col">
          <div class="chart-bar" style="height:${Math.max(15, Math.round((m.amount / maxMrr) * 140))}px;" title="${m.amount.toLocaleString()} F"></div>
          <div style="font-size:0.78rem; color:var(--text-muted);">${m.month}</div>
        </div>
      `).join('');

      document.getElementById('main-content').innerHTML = `
        <div style="margin-bottom:1.25rem; display:flex; justify-content:space-between; align-items:center;">
          <div>
            <h2>Business overview</h2>
            <p style="font-size:0.85rem; color:var(--text-muted);">Administration SaaS — Séparation stricte des données privées officinales</p>
          </div>
          <span class="badge badge-success">🔒 Confidentialité Multi-Tenant Active</span>
        </div>

        <div class="kpi-grid">
          <div class="kpi-card"><div class="kpi-label">Monthly recurring revenue</div><div class="kpi-val">${d.mrr.toLocaleString()} F</div><div class="kpi-sub">+15 %</div></div>
          <div class="kpi-card sec"><div class="kpi-label">Active pharmacies</div><div class="kpi-val">${d.active_count} / ${d.total_organizations}</div><div class="kpi-sub">${d.trial_count} en essai • ${d.overdue_count} retard</div></div>
          <div class="kpi-card"><div class="kpi-label">Annual recurring revenue</div><div class="kpi-val">${d.arr.toLocaleString()} F</div><div class="kpi-sub">Annualized</div></div>
          <div class="kpi-card acc"><div class="kpi-label">Outstanding subscriptions</div><div class="kpi-val">${d.outstanding_invoices_amount.toLocaleString()} F</div><div class="kpi-sub">${d.outstanding_invoices_count} unpaid invoices</div></div>
          <div class="kpi-card dng"><div class="kpi-label">Churn rate</div><div class="kpi-val">${d.churn_rate} %</div><div class="kpi-sub">Monthly</div></div>
        </div>

        <div style="display:grid; grid-template-columns:2fr 1fr; gap:1.5rem; margin-bottom:1.5rem;">
          <div class="card" style="margin-bottom:0;">
            <div class="card-title">Subscription revenue</div>
            <div class="chart-bars">${barsHtml}</div>
          </div>
          <div class="card" style="margin-bottom:0;">
            <div class="card-title">Platform health</div>
            <div style="display:flex; flex-direction:column; gap:0.85rem;">
              <div style="display:flex; justify-content:space-between;"><span>Cloud services</span><span class="badge badge-success">${d.system_health.cloud_services}</span></div>
              <div style="display:flex; justify-content:space-between;"><span>Synchronization service</span><span class="badge badge-success">${d.system_health.sync_service}</span></div>
              <div style="display:flex; justify-content:space-between;"><span>Backup service</span><span class="badge badge-success">${d.system_health.backup_service}</span></div>
              <div style="display:flex; justify-content:space-between;"><span>Terminaux enregistrés</span><b>${d.system_health.registered_devices}</b></div>
            </div>
          </div>
        </div>

        <div class="card">
          <div class="card-title">Customer subscriptions</div>
          <table>
            <thead><tr><th>Pharmacy</th><th>Ville</th><th>Plan</th><th>Status</th><th>Expiration</th><th>Action</th></tr></thead>
            <tbody>
              ${d.organizations.map(o => `
                <tr>
                  <td><b>${o.name}</b><br><small style="color:var(--text-muted)">${o.phone || ''}</small></td>
                  <td>${o.city}</td>
                  <td>${o.plan_name || 'Standard'}</td>
                  <td><span class="badge ${o.subscription_status==='active'?'badge-success':(o.subscription_status==='trial'?'badge-info':'badge-danger')}">${o.subscription_status}</span></td>
                  <td>${o.subscription_expires_at || '-'}</td>
                  <td><button class="btn btn-secondary btn-sm" onclick="extendSub(${o.id}, 30)">+30 jours</button></td>
                </tr>
              `).join('')}
            </tbody>
          </table>
        </div>
      `;
    }

    async function extendSub(phId, days) {
      await api('/api/platform/extend', 'POST', { pharmacy_id: phId, days });
      showToast('Abonnement prolongé.', 'success');
      loadPlatformDashboard();
    }

    function loadOnboardingForm() {
      document.getElementById('main-content').innerHTML = `
        <div class="card" style="max-width:650px; margin:0 auto;">
          <div class="card-title">Onboarding Nouvelle Pharmacie (Création Tenant Isolé)</div>
          <form onsubmit="submitOnboarding(event)">
            <div style="display:grid; grid-template-columns:1fr 1fr; gap:1rem; margin-bottom:1rem;">
              <div><label>Nom Commercial</label><input type="text" id="ob-name" required></div>
              <div><label>Ville</label><input type="text" id="ob-city" value="Douala" required></div>
            </div>
            <div style="display:grid; grid-template-columns:1fr 1fr; gap:1rem; margin-bottom:1rem;">
              <div><label>Identifiant Titulaire</label><input type="text" id="ob-user" required></div>
              <div><label>Mot de passe Initial</label><input type="password" id="ob-pass" required></div>
            </div>
            <button type="submit" class="btn btn-primary" style="width:100%;">Créer l'Officine Isolée (14j essai)</button>
          </form>
        </div>
      `;
    }
    async function submitOnboarding(e) {
      e.preventDefault();
      await api('/api/platform/onboard', 'POST', {
        name: document.getElementById('ob-name').value,
        city: document.getElementById('ob-city').value,
        owner_username: document.getElementById('ob-user').value,
        owner_password: document.getElementById('ob-pass').value
      });
      showToast('Pharmacie créée avec isolation complète.', 'success');
      loadPlatformDashboard();
    }

    async function loadPlansView() {
      const plans = await api('/api/platform/plans');
      document.getElementById('main-content').innerHTML = `
        <div class="card">
          <div class="card-title">Plans d'Abonnement Configurables</div>
          <table>
            <thead><tr><th>Code</th><th>Nom</th><th>Mensuel</th><th>Trimestriel</th><th>Annuel</th><th>Max Succursales</th></tr></thead>
            <tbody>${plans.map(p => `<tr><td><code>${p.code}</code></td><td><b>${p.name}</b></td><td>${p.monthly_price.toLocaleString()} F</td><td>${p.quarterly_price.toLocaleString()} F</td><td>${p.annual_price.toLocaleString()} F</td><td>${p.max_branches}</td></tr>`).join('')}</tbody>
          </table>
        </div>
      `;
    }

    async function loadCRMView() {
      const prospects = await api('/api/platform/crm');
      document.getElementById('main-content').innerHTML = `
        <div class="card">
          <div class="card-title">CRM Commercial Terrain — Pipeline Prospects</div>
          <table>
            <thead><tr><th>Pharmacie</th><th>Contact</th><th>Téléphone</th><th>Ville</th><th>Étape Pipeline</th></tr></thead>
            <tbody>${prospects.map(p => `<tr><td><b>${p.pharmacy_name}</b></td><td>${p.contact_name}</td><td>${p.phone}</td><td>${p.city}</td><td><span class="badge badge-info">${p.stage}</span></td></tr>`).join('')}</tbody>
          </table>
        </div>
      `;
    }

    async function loadSupportView() {
      const tickets = await api('/api/platform/support');
      document.getElementById('main-content').innerHTML = `
        <div class="card">
          <div class="card-title">Centre de Support Technique (Données Patients Masquées)</div>
          <table>
            <thead><tr><th>Pharmacie</th><th>Catégorie</th><th>Priorité</th><th>Sujet</th><th>Description (PII Masquées)</th><th>Statut</th></tr></thead>
            <tbody>${tickets.map(t => `<tr><td><b>${t.pharmacy_name}</b></td><td>${t.category}</td><td>${t.priority}</td><td>${t.subject}</td><td>${t.description_redacted}</td><td><span class="badge badge-warning">${t.status}</span></td></tr>`).join('') || '<tr><td colspan="6" style="text-align:center;">Aucun ticket ouvert.</td></tr>'}</tbody>
          </table>
        </div>
      `;
    }

    // =========================================================================
    // B. ESPACE PRIVÉ DE L'OFFICINE (/workspace)
    // =========================================================================
    let PHARMACY_CFG = {};
    function hasPerm(p) {
      const perms = (CURRENT_USER && CURRENT_USER.permissions) || [];
      return perms.includes('pharmacy_all') || perms.includes(p);
    }
    async function setupPharmacyWorkspaceUI() {
      const r = CURRENT_USER.role;
      const isOwner = (r === 'owner');
      const isFin = hasPerm('finance_view');
      try { PHARMACY_CFG = await api('/api/settings'); } catch (e) { PHARMACY_CFG = {}; }
      const showBranches = (PHARMACY_CFG.branches_enabled === 1);
      const canReceive = hasPerm('receive') || (r === 'cashier' && PHARMACY_CFG.allow_cashier_receive === 1);
      const canPO = hasPerm('purchase_orders') || canReceive;
      const canRx = hasPerm('prescription_create') || hasPerm('prescription_view_all');

      document.getElementById('brand-env-title').innerText = 'PharmaClair';
      document.getElementById('btn-mobile-switch').style.display = isOwner ? 'inline-flex' : 'none';

      const nav = document.getElementById('sidebar-nav');
      if (isOwner) {
        nav.innerHTML = `
          <div class="nav-section">SUPERVISION DIRECTION</div>
          <button class="nav-btn active" onclick="loadOwnerDashboard()">Tableau de bord</button>
          <button class="nav-btn" onclick="loadApprovalsModule()">Centre d'approbations</button>
          <button class="nav-btn" onclick="loadTasksModule()">Tâches équipe</button>
          <div class="nav-section">OPÉRATIONS OFFICINE</div>
          <button class="nav-btn" onclick="loadPOS()">Point de vente</button>
          <button class="nav-btn" onclick="loadSalesView()">Ventes et encaissements</button>
          <button class="nav-btn" onclick="loadCustomersModule()">Dossiers clients</button>
          <button class="nav-btn" onclick="${(CURRENT_USER.permissions||[]).includes('prescription_view_all') ? 'loadPatientsView()' : 'loadPrescriptionIntakeModule()'}">Ordonnances</button>
          <button class="nav-btn" onclick="loadPsychotropicsView()">Ordonnancier psychotropes</button>
          <button class="nav-btn" onclick="loadInventoryView()">Stocks et catalogue</button>
          <button class="nav-btn" onclick="loadExpiringModule()">Péremptions</button>
          <button class="nav-btn" onclick="loadSupplierReceptionModule()">Réception fournisseur</button>
          <div class="nav-section">GESTION D'ENTREPRISE</div>
          <button class="nav-btn" onclick="loadFinanceView()">Finances & Compte de Résultat</button>
          <button class="nav-btn" onclick="loadInsurancesView()">Créances assurances</button>
          <button class="nav-btn" onclick="loadAuditView()">Sécurité & Audit Antifraude</button>
          <div class="nav-section">ADMINISTRATION</div>
          ${showBranches ? `<button class="nav-btn" onclick="loadBranchesView()">Succursales</button>` : ''}
          <button class="nav-btn" onclick="loadUsersView()">Personnel & Rôles</button>
          <button class="nav-btn" onclick="loadSettingsView()">Paramètres officine</button>
          <button class="nav-btn" onclick="loadSubscriptionView()">Mon abonnement</button>
        `;
        loadOwnerDashboard();
      } else {
        const sec = (title, items) => {
          const valid = items.filter(Boolean);
          return valid.length ? `<div class="nav-section">${title}</div>` + valid.join('') : '';
        };
        const isAcc = (r === 'accountant' || (isFin && !hasPerm('sell') && !hasPerm('stock_view')));
        if (isAcc) {
          nav.innerHTML = sec('COMPTABILITÉ & FINANCES', [
            `<button class="nav-btn active" onclick="loadAccountantDashboard()">Tableau de bord</button>`,
            `<button class="nav-btn" onclick="loadSalesView()">Journal des ventes</button>`,
            `<button class="nav-btn" onclick="loadCashClosingsHistoryView()">Clôtures & Rapports Z</button>`,
            `<button class="nav-btn" onclick="loadInsurancesView()">Créances assurances</button>`,
            `<button class="nav-btn" onclick="loadPurchasesFinanceView()">Achats fournisseurs</button>`,
            `<button class="nav-btn" onclick="loadFinanceView()">Compte de Résultat & Charges</button>`,
            hasPerm('exports') ? `<button class="nav-btn" onclick="loadExportsView()">Exports & SYSCOHADA</button>` : ''
          ]);
          loadAccountantDashboard();
        } else {
          nav.innerHTML =
            sec('OPÉRATIONS QUOTIDIENNES', [
              `<button class="nav-btn active" onclick="loadEmployeeWorkspace()">Mon espace de travail</button>`,
              (hasPerm('own_sales') || hasPerm('sell')) ? `<button class="nav-btn" onclick="loadPOS()">Point de vente</button>` : '',
              (hasPerm('own_sales') || hasPerm('sell')) ? `<button class="nav-btn" onclick="loadSalesView()">Ventes et encaissements</button>` : '',
              hasPerm('cash_count') ? `<button class="nav-btn" onclick="loadMyCashRegister()">Ma caisse</button>` : ''
            ]) +
            sec('OPÉRATIONS PHARMACEUTIQUES', [
              hasPerm('customers') ? `<button class="nav-btn" onclick="loadCustomersModule()">Dossiers clients</button>` : '',
              canRx ? `<button class="nav-btn" onclick="${hasPerm('prescription_view_all') ? 'loadPatientsView()' : 'loadPrescriptionIntakeModule()'}">Ordonnances</button>` : '',
              hasPerm('stock_view') ? `<button class="nav-btn" onclick="loadInventoryView()">Stocks et catalogue</button>` : '',
              hasPerm('stock_view') ? `<button class="nav-btn" onclick="loadExpiringModule()">Péremptions</button>` : '',
              canReceive ? `<button class="nav-btn" onclick="loadSupplierReceptionModule()">Réception fournisseur</button>` : '',
              hasPerm('count') ? `<button class="nav-btn" onclick="loadPhysicalCountModule()">Inventaire physique</button>` : '',
              canPO ? `<button class="nav-btn" onclick="loadPurchaseOrdersModule()">Bons de commande</button>` : '',
              hasPerm('block') ? `<button class="nav-btn" onclick="loadDestructionModule()">Destruction périmés</button>` : '',
              canReceive ? `<button class="nav-btn" onclick="loadSupplierReturnsModule()">Retours fournisseur</button>` : ''
            ]) +
            sec('MON TRAVAIL', [
              hasPerm('tasks') ? `<button class="nav-btn" onclick="loadTasksModule()">Mes tâches</button>` : '',
              hasPerm('requests') ? `<button class="nav-btn" onclick="loadApprovalsModule()">Mes demandes</button>` : ''
            ]) +
            sec('FINANCES', [
              isFin ? `<button class="nav-btn" onclick="loadFinanceView()">Compte de Résultat</button>` : ''
            ]);
          loadEmployeeWorkspace();
        }
      }
    }

    async function loadAccountantDashboard() {
      const [d, s] = await Promise.all([api('/api/finance/dashboard'), api('/api/settings').catch(() => ({}))]);
      if (s.name) document.getElementById('topbar-org-name').innerText = s.name;
      const diffPct = d.prev_month_revenue > 0 ? (((d.month_revenue - d.prev_month_revenue) / d.prev_month_revenue) * 100).toFixed(1) : '0.0';
      document.getElementById('main-content').innerHTML = `
        <div style="margin-bottom:1.25rem;">
          <h2 style="font-size:1.5rem; font-weight:800;">Tableau de bord Comptable</h2>
          <p style="font-size:0.9rem; color:var(--text-muted); margin-top:0.2rem;">Suivi financier, TVA, créances assurances et clôtures de caisse</p>
        </div>
        <div class="kpi-grid">
          <div class="kpi-card" style="cursor:pointer;" onclick="loadSalesView()"><div class="kpi-label">CA du mois</div><div class="kpi-val">${fmtFCFA(d.month_revenue)}</div><div class="kpi-sub">vs même période le mois dernier (${fmtFCFA(d.prev_month_revenue)}) : ${diffPct >= 0 ? '+' : ''}${diffPct} %</div></div>
          <div class="kpi-card sec" style="cursor:pointer;" onclick="loadFinanceView('month')"><div class="kpi-label">Marge brute</div><div class="kpi-val">${d.gross_margin_pct} %</div><div class="kpi-sub">TVA collectée : ${fmtFCFA(d.vat_collected)}</div></div>
          <div class="kpi-card acc" style="cursor:pointer;" onclick="loadFinanceView('month')"><div class="kpi-label">Charges du mois</div><div class="kpi-val">${fmtFCFA(d.month_expenses)}</div><div class="kpi-sub">Résultat net : ${fmtFCFA(d.month_net_profit)} · Résultat estimé fin de mois : <b>${fmtFCFA(d.projected_month_net_profit)}</b> · ${d.expense_rule_label || 'Charges du mois imputées en totalité'}</div></div>
          <div class="kpi-card dng" style="cursor:pointer;" onclick="loadInsurancesView()"><div class="kpi-label">Créances assurances</div><div class="kpi-val">${fmtFCFA(d.receivables_total)}</div><div class="kpi-sub">${d.receivables_count} dossier(s) en attente</div></div>
          <div class="kpi-card" style="cursor:pointer;" onclick="loadCashClosingsHistoryView()"><div class="kpi-label">Écarts de caisse (mois)</div><div class="kpi-val">${fmtFCFA(d.cash_discrepancies_abs)}</div><div class="kpi-sub">${d.cash_discrepancies_count} clôture(s) avec écart</div></div>
          <div class="kpi-card sec"><div class="kpi-label">Valeur du stock (achat)</div><div class="kpi-val">${fmtFCFA(d.inventory_valuation)}</div><div class="kpi-sub">CA taxable : ${fmtFCFA(d.taxable_revenue)}</div></div>
        </div>
        <div class="card">
          <div class="card-title">Accès rapides Comptabilité & Exports</div>
          <div style="display:flex; gap:0.5rem; flex-wrap:wrap;">
            <button class="btn btn-primary" onclick="loadSalesView()">Journal des ventes</button>
            <button class="btn btn-secondary" onclick="loadCashClosingsHistoryView()">Clôtures & Rapports Z</button>
            <button class="btn btn-secondary" onclick="loadInsurancesView()">Créances assurances</button>
            <button class="btn btn-secondary" onclick="loadPurchasesFinanceView()">Achats fournisseurs</button>
            <button class="btn btn-secondary" onclick="loadFinanceView()">Compte de résultat & Charges</button>
            <a class="btn btn-secondary" href="/api/finance/export/syscohada">📥 Export SYSCOHADA</a>
          </div>
        </div>
      `;
    }

    async function loadCashClosingsHistoryView() {
      const rows = await api('/api/cash_closings');
      document.getElementById('main-content').innerHTML = `
        <div class="card">
          <div class="card-title">Historique des Clôtures de Caisse & Rapports Z (Lecture seule)</div>
          <table>
            <thead><tr><th>Caissier</th><th>Ouverture</th><th>Clôture</th><th>Fond initial</th><th>Attendu (Esp.)</th><th>Compté (Esp.)</th><th>Écart</th><th>Autres déclarés</th><th>Commentaire</th></tr></thead>
            <tbody>${rows.map(r => `
              <tr>
                <td><b>${r.cashier_full_name || r.cashier_name}</b></td>
                <td>${r.opened_at_fr || '-'}</td>
                <td>${r.closed_at_fr || '<span class="badge badge-info">Ouverte</span>'}</td>
                <td>${fmtFCFA(r.opening_balance)}</td>
                <td>${r.expected_cash !== null ? fmtFCFA(r.expected_cash) : '-'}</td>
                <td>${r.counted_cash !== null ? fmtFCFA(r.counted_cash) : '-'}</td>
                <td><span class="badge ${(r.diff_cash||0)===0?'badge-success':'badge-danger'}">${r.diff_cash !== null ? fmtFCFA(r.diff_cash) : '-'}</span></td>
                <td><small>OM: ${fmtFCFA(r.declared_om)}<br>MoMo: ${fmtFCFA(r.declared_momo)}<br>Carte: ${fmtFCFA(r.declared_card)}<br>TP: ${fmtFCFA(r.declared_insurance)}</small></td>
                <td>${r.comments || '-'}</td>
              </tr>
            `).join('') || '<tr><td colspan="9">Aucune session de caisse.</td></tr>'}</tbody>
          </table>
        </div>
      `;
    }

    async function loadPurchasesFinanceView() {
      const rows = await api('/api/receive/history');
      const bySup = {};
      rows.forEach(r => { bySup[r.supplier_name] = (bySup[r.supplier_name] || 0) + (r.total_amount || 0); });
      document.getElementById('main-content').innerHTML = `
        <div class="card">
          <div class="card-title">
            <span>Achats Fournisseurs (Bons de réception)</span>
            <a class="btn btn-secondary btn-sm" href="/api/finance/export?kind=purchases">📥 Export Excel/CSV</a>
          </div>
          <div style="display:flex; gap:0.75rem; flex-wrap:wrap; margin-bottom:1rem;">
            ${Object.entries(bySup).map(([sup, amt]) => `<span class="badge badge-info" style="font-size:0.85rem;">${sup} : <b>${fmtFCFA(amt)}</b></span>`).join('')}
          </div>
          <table>
            <thead><tr><th>Date</th><th>Fournisseur</th><th>N° BL</th><th>N° Facture</th><th>Statut</th><th>Montant total</th></tr></thead>
            <tbody>${rows.map(r => `
              <tr>
                <td>${r.ts_fr}</td>
                <td><b>${r.supplier_name}</b></td>
                <td><code>${r.bl_number}</code></td>
                <td>${r.invoice_number || '-'}</td>
                <td><span class="badge badge-success">${trStatus(r.status)}</span></td>
                <td><b>${fmtFCFA(r.total_amount || 0)}</b></td>
              </tr>
            `).join('') || '<tr><td colspan="6">Aucune réception enregistrée.</td></tr>'}</tbody>
          </table>
        </div>
      `;
    }

    async function loadExportsView() {
      document.getElementById('main-content').innerHTML = `
        <div class="card" style="max-width:780px;">
          <div class="card-title">Exports Comptables & Cabinet (SYSCOHADA, TVA, Journaux)</div>
          <div style="display:grid; grid-template-columns:1fr 1fr; gap:0.75rem;">
            <a class="btn btn-primary" href="/api/finance/export/syscohada">📘 Export Écritures SYSCOHADA (CSV/Excel)</a>
            <a class="btn btn-secondary" href="/api/finance/export?kind=pnl&period=all">📊 Compte de Résultat (CSV/Excel)</a>
            <a class="btn btn-secondary" href="/export">🧾 Journal des Ventes (CSV/Excel)</a>
            <a class="btn btn-secondary" href="/api/finance/export?kind=purchases">🚚 Journal des Achats (CSV/Excel)</a>
            <a class="btn btn-secondary" href="/api/finance/export?kind=expenses">💸 Journal des Charges (CSV/Excel)</a>
            <a class="btn btn-secondary" href="/api/finance/export?kind=receivables">🏥 Créances Assurances (CSV/Excel)</a>
          </div>
        </div>
      `;
    }

    async function loadEmployeeWorkspace() {
      if (CURRENT_USER.role === 'accountant') return loadAccountantDashboard();
      const ws = await api('/api/employee/workspace');
      document.getElementById('topbar-org-name').innerText = ws.pharmacy_name || 'Officine';
      const isOpen = !!ws.cash_session;
      const isOverdue = isOpen && ws.cash_session.is_overdue;
      const r = CURRENT_USER.role;
      const canCash = hasPerm('cash_count');
      const canSell = hasPerm('own_sales') || hasPerm('sell');
      const canCust = hasPerm('customers');
      const canRec = hasPerm('receive') || (r === 'cashier' && PHARMACY_CFG.allow_cashier_receive === 1);
      const canStock = hasPerm('stock_view');
      const canCount = hasPerm('count');
      const canRx = hasPerm('prescription_create') || hasPerm('prescription_view_all');
      const canViewAllRx = hasPerm('prescription_view_all');
      const isStockProfile = (r === 'stock' || (canStock && !canSell && !canCash));

      if (isStockProfile) {
        document.getElementById('main-content').innerHTML = `
          <div style="margin-bottom:1.25rem;">
            <h2 style="font-size:1.5rem; font-weight:800;">Espace Magasinier & Gestion des Stocks</h2>
            <p style="font-size:0.9rem; color:var(--text-muted); margin-top:0.2rem;">${ws.date_display}</p>
          </div>

          <div class="kpi-grid">
            <div class="kpi-card err" style="cursor:pointer;" onclick="loadExpiringModule('expired')">
              <div class="kpi-label">Lots périmés</div>
              <div class="kpi-val">${ws.expired_count ?? 0}</div>
            </div>
            <div class="kpi-card acc" style="cursor:pointer;" onclick="loadExpiringModule('30')">
              <div class="kpi-label">Lots ≤ 30 jours</div>
              <div class="kpi-val">${ws.expiring_30_count ?? 0}</div>
            </div>
            <div class="kpi-card sec" style="cursor:pointer;" onclick="loadExpiringModule('90')">
              <div class="kpi-label">À surveiller (31–90 j)</div>
              <div class="kpi-val">${ws.expiring_90_count ?? 0}</div>
            </div>
            <div class="kpi-card ${ws.low_stock_count > 0 ? 'err' : ''}" style="cursor:pointer;" onclick="loadInventoryView('low')">
              <div class="kpi-label">Sous le seuil min.</div>
              <div class="kpi-val">${ws.low_stock_count ?? 0}</div>
            </div>
            <div class="kpi-card" style="cursor:pointer;" onclick="loadSupplierReceptionModule()">
              <div class="kpi-label">Réceptions brouillon</div>
              <div class="kpi-val">${ws.draft_receipts_count ?? 0}</div>
            </div>
            <div class="kpi-card" style="cursor:pointer;" onclick="loadApprovalsModule()">
              <div class="kpi-label">Demandes en attente</div>
              <div class="kpi-val">${ws.pending_requests_count ?? 0}</div>
            </div>
          </div>

          <div style="display:grid; grid-template-columns:repeat(auto-fit, minmax(250px, 1fr)); gap:1rem; margin-bottom:1.75rem;">
            <div class="card" style="margin-bottom:0; cursor:pointer; display:flex; align-items:flex-start; gap:1rem;" onclick="loadSupplierReceptionModule()">
              <div style="background:#ecfdf5; color:#059669; padding:0.7rem; border-radius:10px; font-size:1.2rem;">🚚</div>
              <div><div style="font-weight:700; font-size:1rem;">Réception fournisseur</div><div style="font-size:0.82rem; color:var(--text-muted); margin-top:0.2rem;">Enregistrer une livraison</div></div>
            </div>
            <div class="card" style="margin-bottom:0; cursor:pointer; display:flex; align-items:flex-start; gap:1rem;" onclick="loadPhysicalCountModule()">
              <div style="background:#ecfdf5; color:#059669; padding:0.7rem; border-radius:10px; font-size:1.2rem;">📋</div>
              <div><div style="font-weight:700; font-size:1rem;">Inventaire physique</div><div style="font-size:0.82rem; color:var(--text-muted); margin-top:0.2rem;">Comptage à l'aveugle</div></div>
            </div>
            <div class="card" style="margin-bottom:0; cursor:pointer; display:flex; align-items:flex-start; gap:1rem;" onclick="loadExpiringModule()">
              <div style="background:#ecfdf5; color:#059669; padding:0.7rem; border-radius:10px; font-size:1.2rem;">📅</div>
              <div><div style="font-weight:700; font-size:1rem;">Péremptions</div><div style="font-size:0.82rem; color:var(--text-muted); margin-top:0.2rem;">${ws.expiring_count} lot(s) à surveiller</div></div>
            </div>
            <div class="card" style="margin-bottom:0; cursor:pointer; display:flex; align-items:flex-start; gap:1rem;" onclick="loadPurchaseOrdersModule()">
              <div style="background:#ecfdf5; color:#059669; padding:0.7rem; border-radius:10px; font-size:1.2rem;">🧾</div>
              <div><div style="font-weight:700; font-size:1rem;">Bon de commande</div><div style="font-size:0.82rem; color:var(--text-muted); margin-top:0.2rem;">Réapprovisionner les ruptures</div></div>
            </div>
            <div class="card" style="margin-bottom:0; cursor:pointer; display:flex; align-items:flex-start; gap:1rem;" onclick="loadDestructionModule()">
              <div style="background:#fef2f2; color:#dc2626; padding:0.7rem; border-radius:10px; font-size:1.2rem;">🗑️</div>
              <div><div style="font-weight:700; font-size:1rem;">Destruction des périmés</div><div style="font-size:0.82rem; color:var(--text-muted); margin-top:0.2rem;">Quarantaine & PV</div></div>
            </div>
            <div class="card" style="margin-bottom:0; cursor:pointer; display:flex; align-items:flex-start; gap:1rem;" onclick="loadSupplierReturnsModule()">
              <div style="background:#fff7ed; color:#c2410c; padding:0.7rem; border-radius:10px; font-size:1.2rem;">↩️</div>
              <div><div style="font-weight:700; font-size:1rem;">Retours fournisseur</div><div style="font-size:0.82rem; color:var(--text-muted); margin-top:0.2rem;">Produits non conformes & avoirs</div></div>
            </div>
          </div>

          <div class="card">
            <div class="card-title">Tâches de stock à effectuer</div>
            <div style="display:flex; flex-direction:column; gap:0.75rem;">
              ${(ws.tasks || []).map(t => `
                <div style="display:flex; justify-content:space-between; align-items:center; padding:0.75rem; background:#f8fafc; border-radius:8px;">
                  <div><b>${t.title}</b> <span class="badge badge-info">${trStatus(t.priority)}</span><br><small style="color:var(--text-muted)">${t.instructions}</small></div>
                  <button class="btn btn-primary btn-sm" onclick="completeTask(${t.id})">Terminer</button>
                </div>
              `).join('') || '<p style="color:var(--text-muted);">Aucune tâche de stock en attente.</p>'}
            </div>
          </div>
        `;
        return;
      }

      document.getElementById('main-content').innerHTML = `
        <div style="margin-bottom:1.25rem;">
          <h2 style="font-size:1.5rem; font-weight:800;">Mon espace de travail</h2>
          <p style="font-size:0.9rem; color:var(--text-muted); margin-top:0.2rem;">${ws.date_display}</p>
        </div>

        ${canCash ? `
        <div style="background:${!isOpen || isOverdue ? '#fef2f2' : '#ecfdf5'}; border:1px solid ${!isOpen || isOverdue ? '#fecaca' : '#a7f3d0'}; border-radius:12px; padding:0.95rem 1.25rem; margin-bottom:1.5rem; display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:0.5rem; cursor:pointer;" onclick="loadMyCashRegister()">
          <div style="display:flex; align-items:center; gap:0.6rem; font-weight:700; color:${!isOpen || isOverdue ? '#991b1b' : '#065f46'};">
            <span>${!isOpen ? '🔒 Caisse fermée (Cliquer pour ouvrir)' : (isOverdue ? `⚠️ Caisse non clôturée depuis ${ws.cash_session.days_open} jour(s) — Clôturer avant de vendre` : '✅ Caisse ouverte')}</span>
          </div>
          <div style="font-size:0.85rem; color:${!isOpen || isOverdue ? '#b91c1c' : '#047857'}; font-weight:600;">
            ${isOpen ? 'Depuis le ' + (ws.cash_session.opened_at_fr || ws.cash_session.opened_at) : 'Ouvrir ma session'}
          </div>
        </div>` : ''}

        <div style="display:grid; grid-template-columns:repeat(auto-fit, minmax(260px, 1fr)); gap:1rem; margin-bottom:1.75rem;">
          ${canSell ? `
          <div class="card" style="margin-bottom:0; cursor:pointer; display:flex; align-items:flex-start; gap:1rem;" onclick="loadPOS()">
            <div style="background:#ecfdf5; color:#059669; padding:0.7rem; border-radius:10px; font-size:1.2rem;">🛒</div>
            <div><div style="font-weight:700; font-size:1rem;">Nouvelle vente</div><div style="font-size:0.82rem; color:var(--text-muted); margin-top:0.2rem;">Enregistrer et encaisser</div></div>
          </div>` : ''}

          ${canCust ? `
          <div class="card" style="margin-bottom:0; cursor:pointer; display:flex; align-items:flex-start; gap:1rem;" onclick="loadCustomersModule()">
            <div style="background:#ecfdf5; color:#059669; padding:0.7rem; border-radius:10px; font-size:1.2rem;">👥</div>
            <div><div style="font-weight:700; font-size:1rem;">Dossiers clients</div><div style="font-size:0.82rem; color:var(--text-muted); margin-top:0.2rem;">Rechercher ou enregistrer</div></div>
          </div>` : ''}

          ${canRec ? `
          <div class="card" style="margin-bottom:0; cursor:pointer; display:flex; align-items:flex-start; gap:1rem;" onclick="loadSupplierReceptionModule()">
            <div style="background:#ecfdf5; color:#059669; padding:0.7rem; border-radius:10px; font-size:1.2rem;">🚚</div>
            <div><div style="font-weight:700; font-size:1rem;">Réception fournisseur</div><div style="font-size:0.82rem; color:var(--text-muted); margin-top:0.2rem;">Enregistrer une livraison</div></div>
          </div>` : ''}

          ${canStock ? `
          <div class="card" style="margin-bottom:0; cursor:pointer; display:flex; align-items:flex-start; gap:1rem;" onclick="loadInventoryView()">
            <div style="background:#ecfdf5; color:#059669; padding:0.7rem; border-radius:10px; font-size:1.2rem;">📦</div>
            <div><div style="font-weight:700; font-size:1rem;">Stocks</div><div style="font-size:0.82rem; color:var(--text-muted); margin-top:0.2rem;">Vérifier la disponibilité</div></div>
          </div>
          <div class="card" style="margin-bottom:0; cursor:pointer; display:flex; align-items:flex-start; gap:1rem;" onclick="loadExpiringModule()">
            <div style="background:#ecfdf5; color:#059669; padding:0.7rem; border-radius:10px; font-size:1.2rem;">📅</div>
            <div><div style="font-weight:700; font-size:1rem;">Péremptions</div><div style="font-size:0.82rem; color:var(--text-muted); margin-top:0.2rem;">${ws.expiring_count} lot(s) à surveiller</div></div>
          </div>` : ''}

          ${canCount ? `
          <div class="card" style="margin-bottom:0; cursor:pointer; display:flex; align-items:flex-start; gap:1rem;" onclick="loadPhysicalCountModule()">
            <div style="background:#ecfdf5; color:#059669; padding:0.7rem; border-radius:10px; font-size:1.2rem;">📋</div>
            <div><div style="font-weight:700; font-size:1rem;">Inventaire</div><div style="font-size:0.82rem; color:var(--text-muted); margin-top:0.2rem;">Compter et signaler</div></div>
          </div>` : ''}

          ${canRx ? `
          <div class="card" style="margin-bottom:0; cursor:pointer; display:flex; align-items:flex-start; gap:1rem;" onclick="${canViewAllRx ? 'loadPatientsView()' : 'loadPrescriptionIntakeModule()'}">
            <div style="background:#ecfdf5; color:#059669; padding:0.7rem; border-radius:10px; font-size:1.2rem;">📄</div>
            <div><div style="font-weight:700; font-size:1rem;">Ordonnances</div><div style="font-size:0.82rem; color:var(--text-muted); margin-top:0.2rem;">Saisir et transmettre</div></div>
          </div>` : ''}

          ${canCash ? `
          <div class="card" style="margin-bottom:0; cursor:pointer; display:flex; align-items:flex-start; gap:1rem;" onclick="loadMyCashRegister()">
            <div style="background:#ecfdf5; color:#059669; padding:0.7rem; border-radius:10px; font-size:1.2rem;">💳</div>
            <div><div style="font-weight:700; font-size:1rem;">Ma caisse</div><div style="font-size:0.82rem; color:var(--text-muted); margin-top:0.2rem;">Encaissements et clôture</div></div>
          </div>` : ''}
        </div>

        <div class="card">
          <div class="card-title">Tâches à effectuer</div>
          <div style="display:flex; flex-direction:column; gap:0.75rem;">
            ${canStock ? `
            <div style="display:flex; justify-content:space-between; align-items:center; padding:0.75rem; border-bottom:1px solid var(--border); cursor:pointer;" onclick="loadExpiringModule()">
              <div><b>Vérifier les produits proches de la péremption</b><br><small style="color:var(--text-muted)">${ws.expiring_count} lot(s) concerné(s)</small></div>
              <span>›</span>
            </div>` : ''}
            ${canRec ? `
            <div style="display:flex; justify-content:space-between; align-items:center; padding:0.75rem; border-bottom:1px solid var(--border); cursor:pointer;" onclick="loadSupplierReceptionModule()">
              <div><b>Réceptionner une livraison fournisseur</b><br><small style="color:var(--text-muted)">${ws.pending_deliveries_count} commande(s) attendue(s)</small></div>
              <span>›</span>
            </div>` : ''}
            ${canCount ? `
            <div style="display:flex; justify-content:space-between; align-items:center; padding:0.75rem; border-bottom:1px solid var(--border); cursor:pointer;" onclick="loadPhysicalCountModule()">
              <div><b>Signaler les ruptures de stock</b><br><small style="color:var(--text-muted)">${ws.low_stock_count} référence(s) concernée(s)</small></div>
              <span>›</span>
            </div>` : ''}
            ${(ws.tasks || []).map(t => `
              <div style="display:flex; justify-content:space-between; align-items:center; padding:0.75rem; background:#f8fafc; border-radius:8px;">
                <div><b>${t.title}</b> <span class="badge badge-info">${trStatus(t.priority)}</span><br><small style="color:var(--text-muted)">${t.instructions}</small></div>
                <button class="btn btn-primary btn-sm" onclick="completeTask(${t.id})">Terminer</button>
              </div>
            `).join('')}
          </div>
        </div>
      `;
    }

    let RX_INTAKE_LINES = [];
    async function loadPrescriptionIntakeModule() {
      const [custs, drugs] = await Promise.all([api('/api/customers'), api('/drugs')]);
      window._RX_DRUGS = drugs;
      if (!RX_INTAKE_LINES.length && drugs.length) {
        RX_INTAKE_LINES = [{ drug_id: drugs[0].id, posology: '1 cp matin et soir', qty: 1, refills_total: 1 }];
      }
      document.getElementById('main-content').innerHTML = `
        <div class="card" style="max-width:820px;">
          <div class="card-title">
            <span>Saisie & Transmission d'Ordonnance (Multi-médicaments)</span>
            <button type="button" class="btn btn-secondary btn-sm" onclick="addRxIntakeLine()">+ Ajouter un médicament</button>
          </div>
          <p style="font-size:0.85rem; color:var(--text-muted); margin-bottom:1rem;">Enregistrez l'ordonnance reçue au comptoir pour transmission au pharmacien et chargement rapide au point de vente.</p>
          <form onsubmit="submitPrescriptionIntake(event)">
            <div style="display:grid; grid-template-columns:1fr 1fr 1fr; gap:0.75rem; margin-bottom:1rem;">
              <div><label>Patient / Client</label><select id="rxi-cust" required>${custs.map(c=>`<option value="${c.id}">${c.name} (${c.phone})</option>`).join('')}</select></div>
              <div><label>Médecin prescripteur</label><input id="rxi-doc" placeholder="Dr ..." required></div>
              <div><label>Date limite validité</label><input type="date" id="rxi-exp" value="2027-12-31" required></div>
            </div>
            <table>
              <thead><tr><th>Médicament prescrit</th><th>Posologie</th><th>Qté</th><th>Renouv.</th><th></th></tr></thead>
              <tbody id="rxi-lines-body"></tbody>
            </table>
            <div style="margin:0.75rem 0;">
              <label style="font-size:0.8rem;">Scan / Photo de l'ordonnance (optionnel)</label>
              <input type="file" id="rxi-photo" accept="image/*">
            </div>
            <button type="submit" class="btn btn-primary" style="width:100%;">Transmettre l'ordonnance au pharmacien</button>
          </form>
        </div>
      `;
      renderRxIntakeLines();
    }
    function renderRxIntakeLines() {
      const tb = document.getElementById('rxi-lines-body');
      const drugs = window._RX_DRUGS || [];
      if (!tb) return;
      tb.innerHTML = RX_INTAKE_LINES.map((ln, idx) => `
        <tr>
          <td><select onchange="RX_INTAKE_LINES[${idx}].drug_id=parseInt(this.value)">${drugs.map(d=>`<option value="${d.id}" ${d.id===ln.drug_id?'selected':''}>${d.name} (${d.dosage||''})</option>`).join('')}</select></td>
          <td><input value="${(ln.posology||'').replace(/"/g,'&quot;')}" onchange="RX_INTAKE_LINES[${idx}].posology=this.value" placeholder="Ex: 1 cp x 2/j" required></td>
          <td><input type="number" min="1" value="${ln.qty||1}" onchange="RX_INTAKE_LINES[${idx}].qty=parseInt(this.value)||1" style="width:65px;"></td>
          <td><input type="number" min="1" value="${ln.refills_total||1}" onchange="RX_INTAKE_LINES[${idx}].refills_total=parseInt(this.value)||1" style="width:65px;"></td>
          <td>${RX_INTAKE_LINES.length>1 ? `<button type="button" class="btn btn-danger btn-sm" onclick="RX_INTAKE_LINES.splice(${idx},1); renderRxIntakeLines()">✕</button>` : ''}</td>
        </tr>
      `).join('');
    }
    function addRxIntakeLine() {
      const drugs = window._RX_DRUGS || [];
      if (!drugs.length) return;
      RX_INTAKE_LINES.push({ drug_id: drugs[0].id, posology: '1 cp matin et soir', qty: 1, refills_total: 1 });
      renderRxIntakeLines();
    }
    async function submitPrescriptionIntake(e) {
      e.preventDefault();
      try {
        const res = await api('/api/prescriptions/intake', 'POST', {
          customer_id: parseInt(document.getElementById('rxi-cust').value),
          doctor: document.getElementById('rxi-doc').value.trim(),
          expiry_date: document.getElementById('rxi-exp').value,
          items: RX_INTAKE_LINES
        });
        showToast(`Ordonnance N° ${res.prescription_id} (${res.items_count} médicament(s)) transmise.`, 'success');
        RX_INTAKE_LINES = [];
        loadPrescriptionIntakeModule();
      } catch (err) {
        showToast(err.message, 'error');
      }
    }

    function updateBilletageTotal() {
      const denoms = [10000, 5000, 2000, 1000, 500];
      let tot = 0;
      denoms.forEach(d => {
        const q = parseInt(document.getElementById('bil-' + d)?.value || 0) || 0;
        const sub = q * d;
        const subEl = document.getElementById('bil-sub-' + d);
        if (subEl) subEl.innerText = fmtFCFA(sub);
        tot += sub;
      });
      const coins = parseInt(document.getElementById('bil-coins')?.value || 0) || 0;
      tot += coins;
      const totEl = document.getElementById('bil-total-disp');
      if (totEl) totEl.innerText = fmtFCFA(tot);
      return tot;
    }

    async function loadMyCashRegister() {
      const reg = await api('/api/cash_register/me');
      const s = reg.session;
      const isOpen = s && s.status === 'open';
      document.getElementById('main-content').innerHTML = `
        <div class="card" style="max-width:780px;">
          <div class="card-title">
            <span>Ma Caisse Individuelle (${CURRENT_USER.full_name || CURRENT_USER.username})</span>
            ${isOpen ? `<span class="badge ${reg.is_overdue ? 'badge-danger' : 'badge-success'}">Ouverte depuis le ${s.opened_at_fr || s.opened_at}</span>` : ''}
          </div>
          ${!isOpen ? `
            <p style="margin-bottom:1rem; color:var(--text-muted);">Votre caisse est actuellement fermée. Saisissez votre fond de caisse initial pour démarrer.</p>
            <form onsubmit="openRegister(event)">
              <label>Fond de caisse d'ouverture (FCFA)</label>
              <input type="number" id="reg-open-amt" value="50000" min="0" required style="margin:0.5rem 0 1rem;">
              <button type="submit" class="btn btn-primary" style="width:100%;">Ouvrir ma caisse</button>
            </form>
          ` : `
            ${reg.is_overdue ? `<div style="background:#fef2f2; border:1px solid #fecaca; color:#991b1b; padding:0.75rem 1rem; border-radius:8px; margin-bottom:1rem; font-weight:700;">⚠️ Cette caisse est ouverte depuis ${reg.days_open} jour(s). Clôture obligatoire avant toute nouvelle vente.</div>` : ''}
            ${reg.blind_mode ? `
              <div style="background:#eff6ff; border:1px solid #bfdbfe; color:#1e40af; padding:0.75rem 1rem; border-radius:8px; margin-bottom:1rem; font-size:0.88rem;">
                🔒 <b>Clôture à l'aveugle :</b> comptez physiquement vos billets, pièces et encaissements électroniques. Les montants attendus et les écarts s'afficheront sur le Rapport Z après validation.
              </div>
            ` : `
              <div class="kpi-grid">
                <div class="kpi-card"><div class="kpi-label">Fond Initial</div><div class="kpi-val">${fmtFCFA(s.opening_balance)}</div></div>
                <div class="kpi-card sec"><div class="kpi-label">Ventes Espèces</div><div class="kpi-val">${fmtFCFA(reg.cash_sales)}</div></div>
                <div class="kpi-card acc"><div class="kpi-label">Espèces Attendues</div><div class="kpi-val">${fmtFCFA(reg.expected_cash)}</div></div>
              </div>
            `}
            <form onsubmit="closeRegister(event)">
              <h4 style="margin-bottom:0.5rem; font-size:0.95rem;">Billetage Espèces (FCFA)</h4>
              <table style="margin-bottom:1rem;">
                <thead><tr><th>Coupure</th><th>Quantité</th><th>Sous-total</th></tr></thead>
                <tbody>
                  ${[10000, 5000, 2000, 1000, 500].map(d => `
                    <tr>
                      <td><b>${d.toLocaleString('fr-FR')} FCFA</b></td>
                      <td><input type="number" id="bil-${d}" value="0" min="0" oninput="updateBilletageTotal()" style="width:100px;"></td>
                      <td id="bil-sub-${d}">0 FCFA</td>
                    </tr>
                  `).join('')}
                  <tr>
                    <td><b>Pièces / Monnaie (montant direct)</b></td>
                    <td><input type="number" id="bil-coins" value="0" min="0" oninput="updateBilletageTotal()" style="width:100px;"></td>
                    <td>FCFA</td>
                  </tr>
                </tbody>
              </table>
              <div style="background:#f8fafc; padding:0.75rem 1rem; border-radius:8px; margin-bottom:1rem; display:flex; justify-content:space-between; font-weight:800;">
                <span>Total espèces comptées :</span>
                <span id="bil-total-disp" style="color:var(--primary-dark);">0 FCFA</span>
              </div>

              <h4 style="margin-bottom:0.5rem; font-size:0.95rem;">Autres modes d'encaissement déclarés (FCFA)</h4>
              <div style="display:grid; grid-template-columns:1fr 1fr; gap:0.75rem; margin-bottom:1rem;">
                <div><label>Orange Money</label><input type="number" id="decl-om" value="0" min="0"></div>
                <div><label>MTN MoMo</label><input type="number" id="decl-momo" value="0" min="0"></div>
                <div><label>Carte bancaire</label><input type="number" id="decl-card" value="0" min="0"></div>
                <div><label>Tiers payant / Assurance</label><input type="number" id="decl-ins" value="0" min="0"></div>
              </div>

              <label>Commentaire de clôture (obligatoire si écart > ${fmtFCFA(reg.cash_discrepancy_threshold || 1000)})</label>
              <input type="text" id="reg-close-note" placeholder="RAS ou explication d'écart..." style="margin:0.4rem 0 1rem;">
              <button type="submit" class="btn btn-danger" style="width:100%;">Valider et clôturer ma caisse</button>
            </form>
          `}
        </div>
      `;
    }
    async function openRegister(e) {
      e.preventDefault();
      try {
        await api('/api/cash_register/open', 'POST', { opening_balance: parseInt(document.getElementById('reg-open-amt').value || 0) });
        showToast('Caisse ouverte avec succès.', 'success');
        loadMyCashRegister();
      } catch (err) {
        showToast(err.message, 'error');
      }
    }
    async function closeRegister(e) {
      e.preventDefault();
      try {
        const bil = {
          '10000': parseInt(document.getElementById('bil-10000')?.value || 0) || 0,
          '5000': parseInt(document.getElementById('bil-5000')?.value || 0) || 0,
          '2000': parseInt(document.getElementById('bil-2000')?.value || 0) || 0,
          '1000': parseInt(document.getElementById('bil-1000')?.value || 0) || 0,
          '500': parseInt(document.getElementById('bil-500')?.value || 0) || 0,
          'coins': parseInt(document.getElementById('bil-coins')?.value || 0) || 0,
        };
        const countedCash = updateBilletageTotal();
        const res = await api('/api/cash_register/close', 'POST', {
          counted_cash: countedCash,
          billetage: bil,
          declared_om: parseInt(document.getElementById('decl-om')?.value || 0) || 0,
          declared_momo: parseInt(document.getElementById('decl-momo')?.value || 0) || 0,
          declared_card: parseInt(document.getElementById('decl-card')?.value || 0) || 0,
          declared_insurance: parseInt(document.getElementById('decl-ins')?.value || 0) || 0,
          comments: document.getElementById('reg-close-note').value.trim()
        });
        const diffColor = res.diff_cash === 0 ? '#059669' : '#dc2626';
        document.getElementById('main-content').innerHTML = `
          <div class="card" style="max-width:720px;">
            <div class="card-title">
              <span>Rapport Z de Clôture de Caisse</span>
              <span class="badge badge-success">Clôturée</span>
            </div>
            <table>
              <thead><tr><th>Rubrique</th><th>Attendu</th><th>Déclaré / Compté</th><th>Écart</th></tr></thead>
              <tbody>
                <tr><td>Fond de caisse initial</td><td>${fmtFCFA(res.opening_balance)}</td><td>-</td><td>-</td></tr>
                <tr><td>Espèces (Fond + Ventes ${fmtFCFA(res.cash_sales)})</td><td>${fmtFCFA(res.expected_cash)}</td><td><b>${fmtFCFA(res.counted_cash)}</b></td><td style="color:${diffColor}; font-weight:800;">${res.diff_cash >= 0 ? '+' : ''}${fmtFCFA(res.diff_cash)}</td></tr>
                <tr><td>Orange Money</td><td>${fmtFCFA(res.expected_om)}</td><td>${fmtFCFA(res.declared_om)}</td><td>${fmtFCFA(res.diff_om)}</td></tr>
                <tr><td>MTN MoMo</td><td>${fmtFCFA(res.expected_momo)}</td><td>${fmtFCFA(res.declared_momo)}</td><td>${fmtFCFA(res.diff_momo)}</td></tr>
                <tr><td>Carte bancaire</td><td>${fmtFCFA(res.expected_card)}</td><td>${fmtFCFA(res.declared_card)}</td><td>${fmtFCFA(res.diff_card)}</td></tr>
                <tr><td>Tiers payant / Assurance</td><td>${fmtFCFA(res.expected_insurance)}</td><td>${fmtFCFA(res.declared_insurance)}</td><td>${fmtFCFA(res.diff_insurance)}</td></tr>
              </tbody>
            </table>
            <div style="display:flex; gap:0.75rem; margin-top:1rem;">
              <button class="btn btn-primary" onclick="window.print()">🖨️ Imprimer Rapport Z</button>
              <button class="btn btn-secondary" onclick="loadMyCashRegister()">Nouvelle session</button>
            </div>
          </div>
        `;
        showToast('Caisse clôturée. Rapport Z généré.', 'success');
      } catch (err) {
        showToast(err.message, 'error');
      }
    }

    async function loadExpiringModule(days='90', loc='') {
      const lots = await api('/api/lots/expiring?days=' + days);
      const locs = [...new Set(lots.map(l => l.storage_location || 'Rayon Principal'))].sort();
      const filtered = loc ? lots.filter(l => (l.storage_location || 'Rayon Principal') === loc) : lots;
      document.getElementById('main-content').innerHTML = `
        <div class="card">
          <div class="card-title">
            <span>Produits Proches de la Péremption</span>
            <div style="display:flex; gap:0.5rem; flex-wrap:wrap;">
              <select onchange="loadExpiringModule('${days}', this.value)" style="width:auto;">
                <option value="">Tous emplacements</option>
                ${locs.map(x => `<option value="${x}" ${x===loc?'selected':''}>${x}</option>`).join('')}
              </select>
              <select onchange="loadExpiringModule(this.value, '${loc}')" style="width:auto;">
                <option value="expired" ${days==='expired'?'selected':''}>Déjà périmés</option>
                <option value="7" ${days==='7'?'selected':''}>≤ 7 jours</option>
                <option value="30" ${days==='30'?'selected':''}>≤ 30 jours</option>
                <option value="90" ${days==='90'?'selected':''}>≤ 90 jours</option>
                <option value="180" ${days==='180'?'selected':''}>≤ 180 jours</option>
                <option value="3650" ${days==='3650'?'selected':''}>Tous les lots</option>
              </select>
            </div>
          </div>
          <table>
            <thead><tr><th>Médicament</th><th>Lot</th><th>Emplacement</th><th>Expiration</th><th>Jours</th><th>Qté</th><th>Statut</th></tr></thead>
            <tbody>${filtered.map(l => `
              <tr>
                <td><b>${l.drug_name}</b><br><small>${l.dosage||''} ${l.form||''}</small></td>
                <td><code>${l.lot_no}</code></td>
                <td>${l.storage_location}</td>
                <td>${l.expiry_fr || l.expiry}</td>
                <td><span class="badge ${l.days_left<0?'badge-danger':(l.days_left<=30?'badge-danger':'badge-warning')}">${l.days_left} j (${l.label || l.expiry_status_label || trStatus(l.status)})</span></td>
                <td><b>${l.qty}</b></td>
                <td><span class="badge ${l.days_left<0||l.days_left<=30?'badge-danger':(l.days_left<=90?'badge-warning':'badge-success')}">${l.label || l.expiry_status_label || trStatus(l.status)}</span></td>
              </tr>
            `).join('') || '<tr><td colspan="7" style="text-align:center;">Aucun lot dans cette plage.</td></tr>'}</tbody>
          </table>
        </div>
      `;
    }

    let RECEPTION_LINES = [];
    async function loadSupplierReceptionModule() {
      const drugs = await api('/drugs');
      window.DRUGS_FOR_REC = drugs;
      if (RECEPTION_LINES.length === 0 && drugs.length > 0) {
        RECEPTION_LINES.push({ drug_id: drugs[0].id, lot_no: '', expiry: '2027-12', qty: 0, purchase_cost: drugs[0].purchase_price || 0, condition: 'ok' });
      }
      const hist = await api('/api/receive/history');
      document.getElementById('main-content').innerHTML = `
        <div class="card">
          <div class="card-title">
            <span>Réception Fournisseur Multi-Produits</span>
            <button class="btn btn-secondary btn-sm" onclick="addReceptionLine()">+ Ajouter une ligne</button>
          </div>
          <div style="display:grid; grid-template-columns:1fr 1fr 1fr 1fr; gap:0.75rem; margin-bottom:1rem;">
            <div>
              <label style="font-size:0.8rem;font-weight:600;">Fournisseur / Grossiste</label>
              <select id="del-sup">
                <option value="Laborex Cameroun">Laborex Cameroun</option>
                <option value="UbiPharm Cameroun">UbiPharm Cameroun</option>
                <option value="CENAME">CENAME</option>
                <option value="Eurapharma">Eurapharma</option>
                <option value="Autre fournisseur">Autre fournisseur</option>
              </select>
            </div>
            <div><label style="font-size:0.8rem;font-weight:600;">N° Bon de Livraison (BL)</label><input id="del-bl" placeholder="BL-2026-..." required></div>
            <div><label style="font-size:0.8rem;font-weight:600;">N° Facture</label><input id="del-inv" placeholder="FAC-2026-..."></div>
            <div><label style="font-size:0.8rem;font-weight:600;">Scan Code-Barres</label><input id="del-scan" placeholder="Scanner code-barres..." onchange="addByBarcode(this.value); this.value='';"></div>
          </div>

          <div style="margin-bottom:0.75rem;">
            <label style="font-size:0.78rem; color:var(--text-muted);">Import rapide CSV (format: <code>ref_ou_barcode,lot_no,expiry,qty</code> une ligne par produit)</label>
            <div style="display:flex; gap:0.5rem; margin-top:0.25rem;">
              <textarea id="del-csv" rows="2" placeholder="PAR-500,LT-999,2027-12,50"></textarea>
              <button type="button" class="btn btn-secondary btn-sm" onclick="importDeliveryCSV()">Importer CSV</button>
            </div>
          </div>

          <table>
            <thead><tr><th>Médicament</th><th>N° Lot</th><th>Expiration</th><th>Qté</th><th>Prix Achat Unit.</th><th>Total Ligne</th><th>État</th><th>Action</th></tr></thead>
            <tbody id="rec-lines-body"></tbody>
          </table>

          <div style="text-align:right; font-size:1.1rem; font-weight:800; margin-top:0.75rem;" id="rec-bl-total">Total BL : 0 FCFA</div>

          <div style="display:flex; gap:0.75rem; margin-top:1rem;">
            <button type="button" class="btn btn-secondary" onclick="submitDelivery('draft')">💾 Enregistrer Brouillon</button>
            <button type="button" class="btn btn-primary" style="flex:1;" onclick="submitDelivery('accepted')">✅ Valider Toute la Livraison</button>
          </div>
        </div>

        <div class="card">
          <div class="card-title">Historique des Bons de Réception</div>
          <table><thead><tr><th>Date</th><th>BL</th><th>Fournisseur</th><th>Réceptionné par</th><th>Lignes</th><th>Total</th><th>Statut</th></tr></thead>
          <tbody>${hist.map(h=>{
            let cnt = 0; try { cnt = JSON.parse(h.items_json||'[]').length; } catch(e){}
            return `<tr><td>${h.ts_fr || fmtDateFR(h.created_at)}</td><td><b>${h.bl_number}</b></td><td>${h.supplier_name}</td><td>${h.receiver_name}</td><td>${cnt}</td><td>${fmtFCFA(h.total_amount||0)}</td><td><span class="badge ${h.status==='accepted'?'badge-success':'badge-warning'}">${trStatus(h.status)}</span></td></tr>`;
          }).join('')}</tbody></table>
        </div>
      `;
      renderReceptionLines();
    }

    function renderReceptionLines() {
      const drugs = window.DRUGS_FOR_REC || [];
      const tb = document.getElementById('rec-lines-body');
      if (!tb) return;
      let blTotal = 0;
      tb.innerHTML = RECEPTION_LINES.map((ln, idx) => {
        const d = drugs.find(x => x.id === ln.drug_id) || {};
        const cost = parseInt(ln.purchase_cost || 0);
        const lineTot = cost * (parseInt(ln.qty) || 0);
        blTotal += lineTot;
        const refCost = d.purchase_price || 0;
        const diff = (refCost > 0 && cost > 0 && cost !== refCost) ? (cost - refCost) : 0;
        return `
        <tr style="${diff !== 0 ? 'background:#fff7ed;' : ''}">
          <td>
            <select onchange="RECEPTION_LINES[${idx}].drug_id=parseInt(this.value); renderReceptionLines()">${drugs.map(x=>`<option value="${x.id}" ${x.id===ln.drug_id?'selected':''}>${x.name}</option>`).join('')}</select>
            ${diff !== 0 ? `<small style="color:#c2410c; font-weight:700;">⚠️ Écart de prix : ${diff>0?'+':''}${fmtFCFA(diff)}</small>` : ''}
          </td>
          <td><input value="${ln.lot_no}" onchange="RECEPTION_LINES[${idx}].lot_no=this.value" placeholder="LT-..."></td>
          <td><input value="${ln.expiry}" onchange="RECEPTION_LINES[${idx}].expiry=this.value" placeholder="2027-12"></td>
          <td><input type="number" min="1" value="${ln.qty}" onchange="RECEPTION_LINES[${idx}].qty=parseInt(this.value); renderReceptionLines()" style="width:75px;"></td>
          <td><input type="number" min="0" value="${cost}" onchange="RECEPTION_LINES[${idx}].purchase_cost=parseInt(this.value); renderReceptionLines()" style="width:95px;"></td>
          <td><b>${fmtFCFA(lineTot)}</b></td>
          <td><select onchange="RECEPTION_LINES[${idx}].condition=this.value"><option value="ok" ${ln.condition==='ok'?'selected':''}>Conforme</option><option value="damaged" ${ln.condition==='damaged'?'selected':''}>Endommagé</option></select></td>
          <td><button class="btn btn-danger btn-sm" onclick="RECEPTION_LINES.splice(${idx},1); renderReceptionLines()">✕</button></td>
        </tr>`;
      }).join('');
      const totEl = document.getElementById('rec-bl-total');
      if (totEl) totEl.innerText = 'Total BL : ' + fmtFCFA(blTotal);
    }
    function addReceptionLine() {
      const drugs = window.DRUGS_FOR_REC || [];
      if (!drugs.length) return;
      RECEPTION_LINES.push({ drug_id: drugs[0].id, lot_no: '', expiry: '2027-12', qty: 0, condition: 'ok' });
      renderReceptionLines();
    }
    function addByBarcode(code) {
      const drugs = window.DRUGS_FOR_REC || [];
      const found = drugs.find(d => d.barcode === code.trim() || d.ref === code.trim());
      if (!found) return showToast('Code-barres ou référence introuvable : ' + code, 'error');
      RECEPTION_LINES.push({ drug_id: found.id, lot_no: '', expiry: '2027-12', qty: 1, condition: 'ok' });
      renderReceptionLines();
    }
    function importDeliveryCSV() {
      const txt = (document.getElementById('del-csv').value || '').trim();
      if (!txt) return;
      const drugs = window.DRUGS_FOR_REC || [];
      let added = 0;
      txt.split(/\\r?\\n/).forEach(line => {
        const parts = line.split(',').map(s => s.trim());
        if (parts.length >= 4) {
          const found = drugs.find(d => d.ref === parts[0] || d.barcode === parts[0]);
          if (found) {
            RECEPTION_LINES.push({ drug_id: found.id, lot_no: parts[1], expiry: parts[2], qty: parseInt(parts[3]) || 1, condition: 'ok' });
            added++;
          }
        }
      });
      renderReceptionLines();
      showToast(added + ' ligne(s) importée(s) depuis le CSV.', 'success');
    }
    async function submitDelivery(status) {
      const bl = document.getElementById('del-bl').value.trim();
      const sup = document.getElementById('del-sup').value.trim();
      const inv = (document.getElementById('del-inv')?.value || '').trim();
      if (!bl) return showToast('Veuillez saisir le numéro de Bon de Livraison (BL).', 'error');
      const validLines = RECEPTION_LINES.filter(l => l.lot_no && l.qty > 0);
      if (!validLines.length) return showToast('Veuillez renseigner au moins une ligne complète (N° Lot et Qté > 0).', 'error');
      const res = await api('/api/receive/delivery', 'POST', { supplier_name: sup, bl_number: bl, invoice_number: inv, status: status, items: validLines });
      RECEPTION_LINES = [];
      showToast(status === 'draft' ? `Brouillon #${res.receipt_id} enregistré.` : `Livraison BL ${bl} validée (${res.items_count} lignes) et mise en stock !`, 'success');
      loadSupplierReceptionModule();
    }

    let COUNT_ITEMS_CACHE = [];
    async function loadPhysicalCountModule(cat='') {
      const items = await api('/api/inventory/count_items' + (cat ? '?category=' + encodeURIComponent(cat) : ''));
      COUNT_ITEMS_CACHE = Array.isArray(items) ? items : [];
      const isBlind = !(COUNT_ITEMS_CACHE.length && COUNT_ITEMS_CACHE[0].system_qty !== undefined);
      const cats = [...new Set(COUNT_ITEMS_CACHE.map(i => i.category || 'Général'))].sort();
      document.getElementById('main-content').innerHTML = `
        <div class="card">
          <div class="card-title">
            <span>Inventaire Physique${isBlind ? " (Comptage à l'aveugle)" : ""}</span>
            <select id="cnt-cat" onchange="loadPhysicalCountModule(this.value)" style="max-width:220px;">
              <option value="">Toutes catégories</option>
              ${cats.map(c => `<option value="${c}" ${c===cat?'selected':''}>${c}</option>`).join('')}
            </select>
          </div>
          ${isBlind ? `<p style="font-size:0.85rem; color:var(--text-muted); margin-bottom:0.75rem;">Comptez les boîtes physiquement présentes en rayon sans connaître le stock théorique, puis soumettez le comptage au titulaire.</p>` : ''}
          <table>
            <thead><tr><th>Médicament</th><th>Catégorie</th><th>Lot</th><th>Expiration</th>${isBlind ? '' : '<th>Stock Système</th>'}<th>Quantité Comptée</th><th>Motif / Note</th></tr></thead>
            <tbody>${COUNT_ITEMS_CACHE.map(l=>`
              <tr>
                <td><b>${l.drug_name}</b></td>
                <td>${l.category || 'Général'}</td>
                <td><code>${l.lot_no}</code></td>
                <td>${l.expiry_fr || l.expiry}</td>
                ${isBlind ? '' : `<td>${l.system_qty}</td>`}
                <td><input type="number" min="0" id="cnt-${l.id}" value="" placeholder="Saisir..." style="width:95px;"></td>
                <td><input type="text" id="note-${l.id}" placeholder="Motif si écart..."></td>
              </tr>
            `).join('') || '<tr><td colspan="7" style="text-align:center;">Aucun lot actif dans cette catégorie.</td></tr>'}</tbody>
          </table>
          <div style="margin-top:1rem; text-align:right;">
            <button class="btn btn-primary" onclick="submitBatchCount()">Soumettre tout le comptage</button>
          </div>
        </div>
      `;
    }
    async function submitBatchCount() {
      const items = [];
      for (const l of COUNT_ITEMS_CACHE) {
        const val = document.getElementById('cnt-' + l.id)?.value;
        if (val !== undefined && val.trim() !== '') {
          const q = parseInt(val);
          if (isNaN(q) || q < 0) return showToast('Quantité invalide pour ' + l.drug_name, 'error');
          items.push({ lot_id: l.id, counted_qty: q, note: document.getElementById('note-' + l.id)?.value || '' });
        }
      }
      if (!items.length) return showToast('Veuillez saisir au moins une quantité comptée.', 'error');
      try {
        const res = await api('/api/inventory/count_batch', 'POST', { items });
        showToast(`${res.submitted} lot(s) soumis (${res.discrepancies} écart(s) signalé(s) au titulaire).`, 'success');
        loadPhysicalCountModule(document.getElementById('cnt-cat')?.value || '');
      } catch (err) {
        showToast(err.message, 'error');
      }
    }

    let CUSTOMERS_CACHE = [];
    async function loadCustomersModule() {
      CUSTOMERS_CACHE = await api('/api/customers');
      document.getElementById('main-content').innerHTML = `
        <div class="card" style="max-width:750px;">
          <div class="card-title">Nouveau Client</div>
          <form onsubmit="createCust(event)" style="display:grid; grid-template-columns:1fr 1fr 1fr auto; gap:0.5rem;">
            <input id="c-name" placeholder="Nom complet" required>
            <input id="c-phone" placeholder="Téléphone (+237...)" required>
            <input id="c-ins" placeholder="Assurance (Optionnel)">
            <button type="submit" class="btn btn-primary">Enregistrer</button>
          </form>
        </div>
        <div class="card">
          <div class="card-title">
            <span>Répertoire Clients</span>
            <input type="text" id="cust-q" placeholder="Rechercher nom ou téléphone..." oninput="renderCustomersTable()" style="max-width:260px;">
          </div>
          <table><thead><tr><th>Nom</th><th>Téléphone</th><th>Assurance</th><th>Action</th></tr></thead><tbody id="cust-tbody"></tbody></table>
        </div>
      `;
      renderCustomersTable();
    }
    function renderCustomersTable() {
      const q = (document.getElementById('cust-q')?.value || '').toLowerCase();
      const tb = document.getElementById('cust-tbody');
      if (!tb) return;
      tb.innerHTML = CUSTOMERS_CACHE.filter(c => c.name.toLowerCase().includes(q) || (c.phone||'').includes(q)).map(c => `
        <tr>
          <td><b>${c.name}</b></td>
          <td>${c.phone}</td>
          <td>${c.insurance_info || '-'}</td>
          <td>
            <button class="btn btn-secondary btn-sm" onclick="editCust(${c.id})">Modifier</button>
            <button class="btn btn-secondary btn-sm" onclick="viewCustHistory(${c.id})">Historique</button>
          </td>
        </tr>
      `).join('');
    }
    async function editCust(id) {
      const c = CUSTOMERS_CACHE.find(x => x.id === id);
      if (!c) return;
      showModalHtml('Modifier le client', `
        <form onsubmit="saveEditCust(event, ${id})" style="display:flex; flex-direction:column; gap:0.65rem;">
          <div><label>Nom complet</label><input id="ec-name" value="${(c.name||'').replace(/"/g,'&quot;')}" required></div>
          <div><label>Téléphone</label><input id="ec-phone" value="${(c.phone||'').replace(/"/g,'&quot;')}" required></div>
          <div><label>Assurance / Tiers payant</label><input id="ec-ins" value="${(c.insurance_info||'').replace(/"/g,'&quot;')}"></div>
          <button type="submit" class="btn btn-primary">Enregistrer</button>
        </form>
      `);
    }
    async function saveEditCust(e, id) {
      e.preventDefault();
      await api('/api/customers/update', 'POST', {
        customer_id: id,
        name: document.getElementById('ec-name').value.trim(),
        phone: document.getElementById('ec-phone').value.trim(),
        insurance_info: document.getElementById('ec-ins').value.trim()
      });
      document.getElementById('info-modal').style.display = 'none';
      showToast('Dossier client mis à jour.', 'success');
      loadCustomersModule();
    }
    async function viewCustHistory(id) {
      const d = await api('/api/customers/' + id);
      const txs = (d.transactions || []).map(t => `- Ticket ${t.receipt_no} : ${fmtFCFA(t.total)} (${fmtDateTimeFR(t.ts)})`).join('\\n');
      showModalInfo(`Dossier Client : ${d.name} (${d.phone})`, `Transactions récentes :\\n${txs || 'Aucune transaction'}`);
    }
    async function createCust(e) {
      e.preventDefault();
      await api('/api/customers/create', 'POST', { name: document.getElementById('c-name').value, phone: document.getElementById('c-phone').value, insurance_info: document.getElementById('c-ins').value });
      loadCustomersModule();
    }

    let TASKS_USERS_CACHE = [];
    async function loadTasksModule() {
      const isMgr = ['owner', 'branch_manager'].includes(CURRENT_USER.role);
      const [tasks, users] = await Promise.all([
        api('/api/tasks'),
        isMgr ? api('/users').catch(() => []) : Promise.resolve([])
      ]);
      TASKS_USERS_CACHE = users || [];
      document.getElementById('main-content').innerHTML = `
        ${isMgr && TASKS_USERS_CACHE.length ? `
        <div class="card">
          <div class="card-title">Assigner une nouvelle tâche</div>
          <form onsubmit="createTaskForm(event)" style="display:grid; grid-template-columns:1fr 1fr 1fr auto; gap:0.65rem; align-items:end;">
            <div>
              <label>Type de tâche</label>
              <select id="tk-type" onchange="suggestTaskAssignee(this.value)">
                <option value="stock">Stock / Péremptions / Réception</option>
                <option value="cashier">Caisse / Vente</option>
                <option value="pharmacist">Clinique / Ordonnance</option>
              </select>
            </div>
            <div>
              <label>Assigner à</label>
              <select id="tk-user">${TASKS_USERS_CACHE.filter(u=>u.active).map(u=>`<option value="${u.id}" data-role="${u.role}">${u.full_name || u.username} (${trRole(u.role)})</option>`).join('')}</select>
            </div>
            <div><label>Priorité</label><select id="tk-prio"><option value="normal">Normale</option><option value="high">Haute</option></select></div>
            <div><button type="submit" class="btn btn-primary">Assigner</button></div>
            <div style="grid-column:span 2;"><label>Titre</label><input id="tk-title" placeholder="Ex: Vérifier les lots critiques" required></div>
            <div style="grid-column:span 2;"><label>Instructions</label><input id="tk-instr" placeholder="Détails de la tâche..."></div>
          </form>
        </div>` : ''}
        <div class="card">
          <div class="card-title">Tâches Opérationnelles</div>
          <table><thead><tr><th>Tâche</th><th>Assignée à</th><th>Priorité</th><th>Statut</th><th>Action</th></tr></thead>
          <tbody>${tasks.map(t=>`
            <tr>
              <td><b>${t.title}</b><br><small>${t.instructions}</small></td>
              <td>${t.assignee_name || 'Équipe'}</td>
              <td><span class="badge badge-info">${trStatus(t.priority)}</span></td>
              <td><span class="badge ${t.status==='completed'?'badge-success':'badge-warning'}">${trStatus(t.status)}</span></td>
              <td>${t.status==='pending' ? `<button class="btn btn-primary btn-sm" onclick="completeTask(${t.id})">Terminer</button>` : '✓'}</td>
            </tr>
          `).join('') || '<tr><td colspan="5" style="text-align:center;">Aucune tâche assignée.</td></tr>'}</tbody></table>
        </div>
      `;
      if (isMgr && TASKS_USERS_CACHE.length) suggestTaskAssignee('stock');
    }
    function suggestTaskAssignee(kind) {
      const sel = document.getElementById('tk-user');
      if (!sel) return;
      const opt = Array.from(sel.options).find(o => o.dataset.role === kind);
      if (opt) sel.value = opt.value;
    }
    async function createTaskForm(e) {
      e.preventDefault();
      await api('/api/tasks/create', 'POST', {
        assigned_to: parseInt(document.getElementById('tk-user').value),
        title: document.getElementById('tk-title').value.trim(),
        instructions: document.getElementById('tk-instr').value.trim(),
        priority: document.getElementById('tk-prio').value
      });
      showToast('Tâche assignée avec succès.', 'success');
      loadTasksModule();
    }
    async function completeTask(id) {
      await api('/api/tasks/complete', 'POST', { task_id: id, completion_note: 'Effectué' });
      showToast('Tâche marquée terminée.', 'success');
      if (CURRENT_USER.role === 'owner') loadTasksModule(); else loadEmployeeWorkspace();
    }

    function trReqType(t) {
      return { stock_adjustment: 'Ajustement de stock', return_supplier: 'Retour fournisseur', destruction: 'Destruction périmés' }[t] || t;
    }
    async function loadApprovalsModule() {
      const reqs = await api('/api/approvals');
      const isApprover = ['owner', 'branch_manager'].includes(CURRENT_USER.role);
      const title = isApprover ? "Centre d'Approbations & Demandes d'Ajustement" : "Mes demandes";
      document.getElementById('main-content').innerHTML = `
        <div class="card">
          <div class="card-title">${title}</div>
          <table><thead><tr><th>Type</th><th>Employé</th><th>Motif</th><th>Statut</th><th>Action</th></tr></thead>
          <tbody>${reqs.map(r=>`
            <tr>
              <td><b>${trReqType(r.request_type)}</b></td>
              <td>${r.requester_name}</td>
              <td>${r.reason}</td>
              <td><span class="badge ${r.status==='approved'?'badge-success':(r.status==='rejected'?'badge-danger':'badge-warning')}">${r.status==='pending'?'En attente':(r.status==='approved'?'Approuvée':(r.status==='rejected'?'Rejetée':trStatus(r.status)))}</span></td>
              <td>${isApprover && r.status==='pending' ? `
                <button class="btn btn-primary btn-sm" onclick="reviewReq(${r.id}, 'approved')">Approuver</button>
                <button class="btn btn-danger btn-sm" onclick="reviewReq(${r.id}, 'rejected')">Rejeter</button>
              ` : (r.review_note || '-')}</td>
            </tr>
          `).join('') || '<tr><td colspan="5" style="text-align:center;">Aucune demande en attente.</td></tr>'}</tbody></table>
        </div>
      `;
    }
    async function reviewReq(id, dec) {
      await api('/api/approvals/review', 'POST', { request_id: id, decision: dec });
      loadApprovalsModule();
    }

    function toggleMobileOwner() {
      const desk = document.getElementById('desktop-layout');
      const mob = document.getElementById('mobile-owner-view');
      if (mob.style.display === 'flex') { mob.style.display = 'none'; desk.style.display = 'flex'; }
      else { mob.style.display = 'flex'; desk.style.display = 'none'; loadOwnerDashboard(); }
    }

    async function loadOwnerDashboard() {
      const s = await api('/owner/stats');
      if (s.pharmacy && s.pharmacy.name) {
        document.getElementById('topbar-org-name').innerText = s.pharmacy.name;
        document.getElementById('mob-ph-name').innerText = s.pharmacy.name;
      }
      document.getElementById('mob-sales').innerText = fmtFCFA(s.total_revenue_today);
      document.getElementById('mob-trend').innerText = (s.trend_pct >= 0 ? '+' : '') + s.trend_pct + ' % par rapport à hier';
      document.getElementById('mob-profit').innerText = fmtFCFA(s.estimated_profit);
      document.getElementById('mob-tx').innerText = s.count_sales_today;
      document.getElementById('mob-emp').innerText = s.active_employees_ratio;
      document.getElementById('mob-diff').innerText = fmtFCFA(s.cash_discrepancy);
      document.getElementById('mob-alert-low').innerText = `⚠️ ${s.low_stock_count} produit(s) en stock faible`;
      document.getElementById('mob-alert-exp').innerText = `⏳ ${s.expiring_count} lot(s) à péremption imminente`;

      // Approbations & Top 5 sur vue mobile
      try {
        const reqs = (await api('/api/approvals')).filter(r => r.status === 'pending');
        const mobApp = document.getElementById('mob-approvals-box');
        if (mobApp) {
          mobApp.innerHTML = reqs.length ? reqs.map(r => `
            <div class="card" style="padding:0.85rem; margin-bottom:0.5rem;">
              <div style="font-weight:700; font-size:0.88rem;">${r.request_type} (${r.requester_name})</div>
              <div style="font-size:0.8rem; color:var(--text-muted); margin:0.25rem 0 0.5rem;">${r.reason}</div>
              <div style="display:flex; gap:0.5rem;">
                <button class="btn btn-primary btn-sm" onclick="reviewReq(${r.id}, 'approved'); loadOwnerDashboard();">Approuver</button>
                <button class="btn btn-danger btn-sm" onclick="reviewReq(${r.id}, 'rejected'); loadOwnerDashboard();">Rejeter</button>
              </div>
            </div>`).join('') : '<div style="font-size:0.84rem; color:var(--text-muted);">Aucune demande en attente.</div>';
        }
      } catch (e) {}

      const mobTop5 = document.getElementById('mob-top5-box');
      if (mobTop5) {
        mobTop5.innerHTML = (s.recent_sales || []).slice(0, 5).map(r => `
          <div style="display:flex; justify-content:space-between; padding:0.4rem 0; border-bottom:1px solid var(--border); font-size:0.85rem;">
            <span><b>${r.receipt_no}</b> (${r.cashier})</span>
            <b>${fmtFCFA(r.total)}</b>
          </div>`).join('') || "<div style='font-size:0.84rem; color:var(--text-muted);'>Aucune vente aujourd'hui.</div>";
      }

      const cogsWarning = s.incomplete_cost_data ? `<div style="background:#fef3c7; border:1px solid #f59e0b; color:#92400e; padding:0.75rem 1rem; border-radius:8px; margin-bottom:1rem; font-size:0.85rem;">⚠️ <b>Données de coûts incomplètes</b> : ${s.missing_cost_lines_count} ligne(s) vendue(s) n'ont pas de coût d'achat renseigné.</div>` : '';
      document.getElementById('main-content').innerHTML = `
        <div class="card-title"><h2>Tableau de bord Direction (${s.today_date})</h2></div>
        ${cogsWarning}
        <div class="kpi-grid">
          <div class="kpi-card"><div class="kpi-label">Chiffre d'affaires du jour</div><div class="kpi-val">${fmtFCFA(s.total_revenue_today)}</div><div class="kpi-sub">CA mois : ${fmtFCFA(s.month_revenue || 0)} (${s.trend_pct >= 0 ? '+' : ''}${s.trend_pct} % vs même période le mois dernier)</div></div>
          <div class="kpi-card sec"><div class="kpi-label">Marge brute réelle</div><div class="kpi-val">${fmtFCFA(s.estimated_profit)}</div><div class="kpi-sub">${s.incomplete_cost_data ? "Partielle (coûts manquants)" : "Basé sur coût d'achat des lots"}</div></div>
          <div class="kpi-card acc"><div class="kpi-label">Transactions</div><div class="kpi-val">${s.count_sales_today}</div><div class="kpi-sub">Panier moyen : ${fmtFCFA(s.avg_basket_today)}</div></div>
          <div class="kpi-card dng"><div class="kpi-label">Lots à risque (≤ 3 mois)</div><div class="kpi-val">${s.expiring_count}</div><div class="kpi-sub">Stock faible : ${s.low_stock_count}</div></div>
        </div>
        <div class="card">
          <div class="card-title">Dernières Ventes de l'Officine (Aujourd'hui)</div>
          <table>
            <thead><tr><th>Ticket</th><th>Heure</th><th>Caissier</th><th>Mode</th><th>Total</th><th>Action</th></tr></thead>
            <tbody>${s.recent_sales.map(r => `<tr><td><b>${r.receipt_no}</b></td><td>${r.time}</td><td>${r.cashier}</td><td>${r.method}</td><td><b>${fmtFCFA(r.total)}</b></td><td><button class="btn btn-secondary btn-sm" onclick="openReceipt(${r.id})">Reçu</button></td></tr>`).join('') || "<tr><td colspan='6' style='text-align:center;'>Aucune vente aujourd'hui.</td></tr>"}</tbody>
          </table>
        </div>
      `;
    }

    function fmtFCFA(n) {
      return Math.round(n || 0).toString().replace(/\\B(?=(\\d{3})+(?!\\d))/g, ' ') + ' FCFA';
    }

    let POS_INSURERS = [];
    let POS_CUSTOMERS = [];
    let POS_PRESCRIPTIONS = [];
    async function loadPOS() {
      try {
        const [dr, ins, custs, rxs] = await Promise.all([
          api('/drugs'),
          api('/api/insurers').catch(() => []),
          api('/api/customers').catch(() => []),
          api('/api/prescriptions/pos').catch(() => [])
        ]);
        DRUGS = dr;
        POS_INSURERS = ins || [];
        POS_CUSTOMERS = custs || [];
        POS_PRESCRIPTIONS = rxs || [];
        await PharmaLocalDB.saveDrugs(DRUGS);
      } catch (e) { DRUGS = await PharmaLocalDB.getDrugs(); }
      document.getElementById('main-content').innerHTML = `
        <div class="pos-grid">
          <div class="card">
            <div class="card-title">
              <span>Catalogue Officinal (FEFO)</span>
              ${POS_PRESCRIPTIONS.length ? `
              <div style="display:flex; gap:0.35rem; align-items:center;">
                <select id="pos-rx-pick" style="max-width:230px; font-size:0.82rem;">
                  <option value="">Charger une ordonnance...</option>
                  ${POS_PRESCRIPTIONS.map(p=>`<option value="${p.id}">#${p.id} ${p.customer_name} (${(p.items||[]).length} méd.)</option>`).join('')}
                </select>
                <button class="btn btn-secondary btn-sm" onclick="loadRxIntoCart()">Charger</button>
              </div>` : ''}
            </div>
            <input type="text" id="pos-q" placeholder="Rechercher nom commercial, DCI ou code-barres..." oninput="renderPOSList()" style="margin-bottom:1rem;">
            <table><thead><tr><th>Médicament & Régime</th><th>Prix</th><th>Stock</th><th>Lot FEFO</th><th>Action</th></tr></thead><tbody id="pos-list"></tbody></table>
          </div>
          <div class="card">
            <div class="card-title">
              <span>Panier & Encaissement</span>
              <button class="btn btn-secondary btn-sm" onclick="clearCart()">🗑 Vider</button>
            </div>
            <div id="pos-cart" style="min-height:140px; margin-bottom:1rem;"></div>
            <div id="pos-expiry-warn" style="display:none; background:#fef3c7; border:1px solid #f59e0b; color:#92400e; padding:0.65rem; border-radius:8px; font-size:0.82rem; margin-bottom:0.75rem;"></div>
            <div style="font-size:1.3rem; font-weight:800; margin-bottom:0.75rem;">Total : <span id="pos-tot">0 FCFA</span></div>

            <label style="font-size:0.78rem; font-weight:600; color:var(--text-muted);">Mode de règlement</label>
            <select id="pos-method" onchange="onPayMethodChange()" style="margin:0.25rem 0 0.75rem;">
              <option value="cash">Espèces</option>
              <option value="orange_money">Orange Money</option>
              <option value="mtn_momo">MTN MoMo</option>
              <option value="card">Carte Bancaire</option>
              <option value="tiers_payant">Tiers payant / Assurance</option>
            </select>

            <div id="pos-tp-box" style="display:none; background:#f8fafc; border:1px solid var(--border); padding:0.75rem; border-radius:8px; margin-bottom:0.75rem;">
              <div style="margin-bottom:0.5rem;">
                <label style="font-size:0.78rem; font-weight:600;">Client assuré (optionnel)</label>
                <select id="pos-cust-sel" onchange="onPosCustomerSelect()">
                  <option value="">-- Sélectionner client --</option>
                  ${POS_CUSTOMERS.map(c=>`<option value="${c.id}" data-ins="${c.insurer_id||''}">${c.name} ${c.insurance_info ? '('+c.insurance_info+')' : ''}</option>`).join('')}
                </select>
              </div>
              <div style="display:grid; grid-template-columns:2fr 1fr; gap:0.5rem; margin-bottom:0.5rem;">
                <div>
                  <label style="font-size:0.78rem; font-weight:600;">Organisme payeur</label>
                  <select id="pos-ins-sel" onchange="onPosInsurerSelect()">
                    ${POS_INSURERS.map(i=>`<option value="${i.id}" data-pct="${i.default_coverage_pct||80}">${i.name} (${i.default_coverage_pct||80}%)</option>`).join('') || '<option value="">Aucun assureur</option>'}
                  </select>
                </div>
                <div>
                  <label style="font-size:0.78rem; font-weight:600;">Taux %</label>
                  <input type="number" id="pos-ins-pct" min="0" max="100" value="80" oninput="updateChangeDisplay()">
                </div>
              </div>
              <div style="margin-bottom:0.5rem;">
                <label style="font-size:0.78rem; font-weight:600;">Paiement part patient</label>
                <select id="pos-tp-pat-method" onchange="updateChangeDisplay()">
                  <option value="cash">Espèces</option>
                  <option value="orange_money">Orange Money</option>
                  <option value="mtn_momo">MTN MoMo</option>
                  <option value="card">Carte Bancaire</option>
                </select>
              </div>
              <div id="pos-tp-split" style="font-size:0.86rem; font-weight:700; color:#0f172a;">Part assureur : 0 FCFA • Part patient : 0 FCFA</div>
            </div>

            <div id="pos-momo-box" style="display:none; margin-bottom:0.75rem;">
              <label style="font-size:0.78rem; font-weight:600; color:var(--text-muted);">Référence transaction Mobile Money</label>
              <input type="text" id="pos-momo-ref" placeholder="Ex: MP261205.1234.A56789">
            </div>

            <div id="pos-cash-box" style="margin-bottom:0.75rem;">
              <label style="font-size:0.78rem; font-weight:600; color:var(--text-muted);">Montant reçu (FCFA)</label>
              <input type="number" id="pos-paid" placeholder="Ex: 10000" oninput="updateChangeDisplay()" style="margin-top:0.25rem;">
              <div id="pos-change-box" style="margin-top:0.5rem; padding:0.65rem; border-radius:8px; background:#ecfdf5; color:#065f46; font-size:1.1rem; font-weight:800;">
                Monnaie à rendre : 0 FCFA
              </div>
            </div>

            <button id="pos-checkout-btn" class="btn btn-primary" style="width:100%; padding:0.85rem;" onclick="checkout()">Valider l'encaissement</button>
          </div>
        </div>

        <!-- MODALE ORDONNANCE / PSYCHOTROPE OBLIGATOIRE -->
        <div id="presc-modal" class="modal-overlay" style="display:none;">
          <div class="login-container" style="max-width:480px;">
            <h3 style="margin-bottom:0.5rem;">Ordonnance Obligatoire Requise</h3>
            <p style="font-size:0.85rem; color:var(--text-muted); margin-bottom:1rem;" id="presc-modal-subtitle">Ce panier contient un médicament soumis à prescription.</p>
            <form onsubmit="confirmPrescriptionAndCheckout(event)">
              <div style="margin-bottom:0.75rem;"><label style="font-size:0.8rem;font-weight:600;">Nom complet du patient</label><input id="pm-patient" required></div>
              <div style="margin-bottom:0.75rem;"><label style="font-size:0.8rem;font-weight:600;">Médecin prescripteur</label><input id="pm-doctor" placeholder="Dr. ..." required></div>
              <div style="margin-bottom:0.75rem;"><label style="font-size:0.8rem;font-weight:600;">Date de l'ordonnance</label><input type="date" id="pm-date" required></div>
              <div id="pm-reg-box" style="display:none; margin-bottom:1rem;"><label style="font-size:0.8rem;font-weight:600; color:var(--danger);">N° d'Ordonnancier (Psychotrope / Stupéfiant)</label><input id="pm-regno" placeholder="ORD-2026-..."></div>
              <div style="display:flex; gap:0.5rem;">
                <button type="submit" class="btn btn-primary" style="flex:1;">Confirmer & Encaisser</button>
                <button type="button" class="btn btn-secondary" onclick="document.getElementById('presc-modal').style.display='none'">Annuler</button>
              </div>
            </form>
          </div>
        </div>
      `;
      renderPOSList();
      renderCart();
      onPayMethodChange();
    }

    function renderPOSList() {
      const q = (document.getElementById('pos-q')?.value || '').toLowerCase();
      const tb = document.getElementById('pos-list');
      if (!tb) return;
      tb.innerHTML = DRUGS.filter(d => d.name.toLowerCase().includes(q) || (d.generic_name||'').toLowerCase().includes(q) || (d.barcode||'').includes(q)).map(d => {
        const regBadge = d.prescription_regime === 'psychotropic' ? '<span class="badge badge-danger">Psychotrope</span>' :
                         (d.prescription_regime === 'prescription' ? '<span class="badge badge-warning">Ordonnance</span>' : '');
        const expBadge = d.next_expiry_status === 'critical' ? `<span class="badge badge-warning" title="Expire bientôt">${d.next_lot_no || ''} (${d.next_expiry_fr} – ${d.next_expiry_days} j)</span>` :
                         (d.next_lot_no ? `${d.next_lot_no} (${d.next_expiry_fr || d.next_expiry})` : '-');
        return `
        <tr>
          <td><b>${d.name}</b> ${regBadge}<br><small>${d.generic_name ? d.generic_name + ' • ' : ''}${d.pack}</small></td>
          <td>${fmtFCFA(d.price)}</td>
          <td><span class="badge ${d.sellable>0?'badge-success':'badge-danger'}">${d.sellable}</span></td>
          <td>${expBadge}</td>
          <td><button class="btn btn-primary btn-sm" onclick="addCart(${d.id})" ${d.sellable<=0?'disabled':''}>+</button></td>
        </tr>`;
      }).join('');
    }

    function addCart(id) {
      const d = DRUGS.find(x => x.id === id);
      if (!d || d.sellable <= 0) return showToast('Stock indisponible ou lot périmé.', 'error');
      const ex = CART.find(x => x.drug_id === id);
      if (ex) {
        if (ex.qty + 1 > d.sellable) return showToast(`Stock maximum vendable atteint (${d.sellable} boîtes disponibles).`, 'error');
        ex.qty += 1;
      } else {
        CART.push({
          drug_id: id, name: d.name, price: d.price, qty: 1, max: d.sellable,
          regime: d.prescription_regime || 'free',
          exp_status: d.next_expiry_status, exp_lot: d.next_lot_no, exp_fr: d.next_expiry_fr
        });
      }
      renderCart();
    }

    function resetRxContext() {
      LOADED_RX_ID = null;
      LOADED_CUST_ID = null;
      PENDING_PRESC_INFO = null;
      const sel = document.getElementById('pos-rx-pick');
      if (sel) sel.value = '';
    }
    function updateCartQty(idx, val) {
      const q = parseInt(val);
      if (isNaN(q) || q <= 0) { CART.splice(idx, 1); }
      else if (q > CART[idx].max) { showToast(`Stock vendable insuffisant (max: ${CART[idx].max}).`, 'error'); CART[idx].qty = CART[idx].max; }
      else { CART[idx].qty = q; }
      if (CART.length === 0) resetRxContext();
      renderCart();
    }

    function clearCart() {
      CART = [];
      resetRxContext();
      renderCart();
    }

    function renderCart() {
      const c = document.getElementById('pos-cart');
      if (!c) return;
      let tot = 0;
      const warnings = [];
      c.innerHTML = CART.map((it, i) => {
        tot += it.price * it.qty;
        if (it.exp_status === 'critical') {
          warnings.push(`Lot <b>${it.exp_lot}</b> (${it.name}) expire le <b>${it.exp_fr}</b> — vérifiez avec le patient la durée du traitement.`);
        }
        return `
          <div style="display:flex; justify-content:space-between; align-items:center; padding:0.45rem 0; border-bottom:1px solid var(--border); gap:0.35rem;">
            <div style="flex:1;">
              <div style="font-weight:600; font-size:0.86rem;">${it.name}</div>
              <small style="color:var(--text-muted);">${it.qty} × ${fmtFCFA(it.price)} = <b>${fmtFCFA(it.qty * it.price)}</b></small>
            </div>
            <div style="display:flex; align-items:center; gap:0.25rem;">
              <button class="btn btn-secondary btn-sm" style="padding:0.2rem 0.45rem;" onclick="updateCartQty(${i}, ${it.qty - 1})">−</button>
              <input type="number" min="1" max="${it.max}" value="${it.qty}" onchange="updateCartQty(${i}, this.value)" style="width:52px; padding:0.2rem; text-align:center;">
              <button class="btn btn-secondary btn-sm" style="padding:0.2rem 0.45rem;" onclick="updateCartQty(${i}, ${it.qty + 1})">+</button>
              <button class="btn btn-danger btn-sm" style="padding:0.2rem 0.45rem;" onclick="updateCartQty(${i}, 0)" title="Retirer">🗑</button>
            </div>
          </div>`;
      }).join('') || '<div style="color:var(--text-muted); font-size:0.88rem; padding:1rem 0;">Panier vide</div>';

      const wBox = document.getElementById('pos-expiry-warn');
      if (wBox) {
        if (warnings.length) { wBox.style.display = 'block'; wBox.innerHTML = '⚠️ ' + warnings.join('<br>⚠️ '); }
        else { wBox.style.display = 'none'; }
      }
      document.getElementById('pos-tot').innerText = fmtFCFA(tot);
      updateChangeDisplay();
    }

    let LOADED_RX_ID = null;
    let LOADED_CUST_ID = null;
    function loadRxIntoCart() {
      const pid = parseInt(document.getElementById('pos-rx-pick')?.value || 0);
      const rx = POS_PRESCRIPTIONS.find(x => x.id === pid);
      if (!rx) return;
      CART = [];
      for (const it of (rx.items || [])) {
        const d = DRUGS.find(x => x.id === it.drug_id);
        if (d && d.sellable > 0) {
          CART.push({
            drug_id: d.id, name: d.name, price: d.price,
            qty: Math.min(it.qty || 1, d.sellable), max: d.sellable,
            regime: d.prescription_regime || 'free',
            exp_status: d.next_expiry_status, exp_lot: d.next_lot_no, exp_fr: d.next_expiry_fr
          });
        }
      }
      LOADED_RX_ID = rx.id;
      LOADED_CUST_ID = rx.customer_id;
      PENDING_PRESC_INFO = { patient_name: rx.customer_name, doctor_name: rx.doctor, prescription_date: (rx.ts||'').slice(0,10) };
      renderCart();
      showToast(`Ordonnance #${rx.id} (${rx.customer_name}) chargée dans le panier.`, 'success');
    }
    function onPosCustomerSelect() {
      const sel = document.getElementById('pos-cust-sel');
      const opt = sel?.options[sel.selectedIndex];
      const insId = opt?.dataset?.ins;
      if (insId && document.getElementById('pos-ins-sel')) {
        document.getElementById('pos-ins-sel').value = insId;
        onPosInsurerSelect();
      }
    }
    function onPosInsurerSelect() {
      const sel = document.getElementById('pos-ins-sel');
      const opt = sel?.options[sel.selectedIndex];
      const pct = opt?.dataset?.pct;
      if (pct && document.getElementById('pos-ins-pct')) {
        document.getElementById('pos-ins-pct').value = pct;
      }
      updateChangeDisplay();
    }
    function onPayMethodChange() {
      const m = document.getElementById('pos-method')?.value || 'cash';
      const cashBox = document.getElementById('pos-cash-box');
      const momoBox = document.getElementById('pos-momo-box');
      const tpBox = document.getElementById('pos-tp-box');
      if (tpBox) tpBox.style.display = (m === 'tiers_payant') ? 'block' : 'none';
      if (m === 'tiers_payant') {
        const insSel = document.getElementById('pos-ins-sel');
        const pct = insSel?.options[insSel.selectedIndex]?.dataset?.pct;
        if (pct && document.getElementById('pos-ins-pct')) {
          document.getElementById('pos-ins-pct').value = pct;
        }
      }
      const effMethod = m === 'tiers_payant' ? (document.getElementById('pos-tp-pat-method')?.value || 'cash') : m;
      if (cashBox) cashBox.style.display = (effMethod === 'cash') ? 'block' : 'none';
      if (momoBox) momoBox.style.display = (effMethod === 'orange_money' || effMethod === 'mtn_momo') ? 'block' : 'none';
      updateChangeDisplay();
    }

    function updateChangeDisplay() {
      const m = document.getElementById('pos-method')?.value || 'cash';
      const tot = CART.reduce((a, b) => a + b.price * b.qty, 0);
      const btn = document.getElementById('pos-checkout-btn');
      const box = document.getElementById('pos-change-box');
      if (!btn || !box) return;
      let patDue = tot;
      let effMethod = m;
      if (m === 'tiers_payant') {
        const pct = Math.min(100, Math.max(0, parseInt(document.getElementById('pos-ins-pct')?.value || 0) || 0));
        const insPart = Math.round(tot * pct / 100);
        patDue = tot - insPart;
        const splitEl = document.getElementById('pos-tp-split');
        if (splitEl) splitEl.innerText = `Part assureur : ${fmtFCFA(insPart)} • Part patient : ${fmtFCFA(patDue)}`;
        effMethod = document.getElementById('pos-tp-pat-method')?.value || 'cash';
      }
      const cashBox = document.getElementById('pos-cash-box');
      if (cashBox) cashBox.style.display = (effMethod === 'cash') ? 'block' : 'none';
      if (effMethod !== 'cash') {
        btn.disabled = CART.length === 0;
        return;
      }
      const raw = document.getElementById('pos-paid')?.value;
      const paid = raw === '' || raw === undefined ? patDue : parseInt(raw);
      if (isNaN(paid) || paid < patDue) {
        box.style.background = '#fef2f2';
        box.style.color = '#991b1b';
        box.innerText = 'Montant insuffisant';
        btn.disabled = true;
      } else {
        const diff = paid - patDue;
        box.style.background = '#ecfdf5';
        box.style.color = '#065f46';
        box.innerText = 'Monnaie à rendre : ' + fmtFCFA(diff);
        btn.disabled = CART.length === 0;
      }
    }

    let PENDING_PRESC_INFO = null;
    async function checkout() {
      if (!CART.length) return showToast('Panier vide', 'error');
      const needsPresc = CART.some(i => i.regime === 'prescription' || i.regime === 'psychotropic');
      const needsPsycho = CART.some(i => i.regime === 'psychotropic');
      if (needsPresc && !PENDING_PRESC_INFO) {
        document.getElementById('pm-date').value = new Date().toISOString().slice(0, 10);
        document.getElementById('pm-reg-box').style.display = needsPsycho ? 'block' : 'none';
        document.getElementById('pm-regno').required = needsPsycho;
        document.getElementById('presc-modal').style.display = 'flex';
        return;
      }

      const tot = CART.reduce((a, b) => a + b.price * b.qty, 0);
      const rawMethod = document.getElementById('pos-method').value;
      let method = rawMethod;
      let insurerId = null, insurerPart = 0, patientPart = tot, custId = LOADED_CUST_ID;
      if (rawMethod === 'tiers_payant') {
        insurerId = parseInt(document.getElementById('pos-ins-sel')?.value || 0) || null;
        if (!insurerId) return showToast('Veuillez sélectionner un organisme payeur.', 'error');
        const pct = Math.min(100, Math.max(0, parseInt(document.getElementById('pos-ins-pct')?.value || 0) || 0));
        insurerPart = Math.round(tot * pct / 100);
        patientPart = tot - insurerPart;
        method = document.getElementById('pos-tp-pat-method')?.value || 'cash';
        const cSel = parseInt(document.getElementById('pos-cust-sel')?.value || 0) || null;
        if (cSel) custId = cSel;
      }
      const rawPaid = document.getElementById('pos-paid').value;
      const paid = method === 'cash' ? parseInt(rawPaid || patientPart) : patientPart;
      if (paid < patientPart) return showToast('Montant reçu insuffisant.', 'error');

      const momoOp = (method === 'orange_money' || method === 'mtn_momo') ? method : '';
      const payRef = document.getElementById('pos-momo-ref')?.value || '';
      const items = CART.map(i => [i.drug_id, i.qty]);
      const idem = 'IDEM-' + Date.now();
      const pinfo = PENDING_PRESC_INFO;
      const rxId = LOADED_RX_ID;
      PENDING_PRESC_INFO = null; LOADED_RX_ID = null; LOADED_CUST_ID = null;

      try {
        const res = await api('/sale', 'POST', {
          idem, items, method, paid, customer_id: custId, prescription_id: rxId,
          prescription_info: pinfo, momo_operator: momoOp, payment_ref: payRef,
          insurer_id: insurerId, insurer_part: insurerPart, patient_part: patientPart
        });
        CART = [];
        renderCart();
        openReceipt(res.sale_id);
        loadPOS();
      } catch (e) {
        if (e.message && (e.message.includes('Ordonnance') || e.message.includes('caisse'))) return showToast(e.message, 'error');
        await PharmaLocalDB.queueOutbox({ event_id: 'EVT-' + Date.now(), event_type: 'sale', payload: { idem, items, method, paid, prescription_info: pinfo } });
        CART = []; renderCart();
        showToast('Mode hors-ligne : vente enregistrée dans la file de synchronisation.', 'info');
      }
    }

    function confirmPrescriptionAndCheckout(e) {
      e.preventDefault();
      PENDING_PRESC_INFO = {
        patient_name: document.getElementById('pm-patient').value.trim(),
        doctor_name: document.getElementById('pm-doctor').value.trim(),
        prescription_date: document.getElementById('pm-date').value,
        register_no: document.getElementById('pm-regno').value.trim()
      };
      document.getElementById('presc-modal').style.display = 'none';
      checkout();
    }

    async function openReceipt(id) {
      const r = await api('/receipt/' + id);
      document.getElementById('receipt-box').className = 'receipt-paper' + (r.pharmacy.format === '58mm' ? ' format-58mm' : '');
      document.getElementById('receipt-body').innerHTML = `
        <div style="text-align:center; border-bottom:1px dashed #333; padding-bottom:0.5rem; margin-bottom:0.5rem;">
          <b>${r.pharmacy.name}</b><br>${r.pharmacy.address}<br>NIF: ${r.pharmacy.tax_id}
        </div>
        <div>Ticket: <b>${r.receipt_no}</b><br>${r.full_timestamp}<br>Caissier: ${r.cashier}</div>
        <div style="border-top:1px dashed #333; border-bottom:1px dashed #333; margin:0.5rem 0; padding:0.5rem 0;">
          ${r.lines.map(l => `<div style="display:flex; justify-content:space-between; gap:0.5rem;"><span>${l.qty}x ${l.label}</span><b>${fmtFCFA(l.price*l.qty)}</b></div>`).join('')}
        </div>
        <div style="font-weight:800; font-size:1.1rem;">TOTAL: ${fmtFCFA(r.total)}</div>
        ${r.insurer_part > 0 ? `<div>Part assureur : <b>${fmtFCFA(r.insurer_part)}</b> | Part patient : <b>${fmtFCFA(r.patient_part||0)}</b></div>` : ''}
        <div>Payé : ${fmtFCFA(r.paid)} | Rendu : ${fmtFCFA(r.change)}</div>
      `;
      document.getElementById('receipt-modal').style.display = 'flex';
    }

    let SALES_CACHE = [];
    let SALES_OFFSET = 0;
    async function loadSalesView(offset=0) {
      SALES_OFFSET = Math.max(0, offset);
      SALES_CACHE = await api(`/sales?limit=100&offset=${SALES_OFFSET}`);
      const cashiers = [...new Set(SALES_CACHE.map(r => r.cashier_name).filter(Boolean))].sort();
      const methods = [...new Set(SALES_CACHE.map(r => r.method_label || r.method).filter(Boolean))].sort();
      document.getElementById('main-content').innerHTML = `
        <div class="card">
          <div class="card-title">
            <span>Journal des Ventes</span>
            <a id="sv-export-link" class="btn btn-secondary btn-sm" href="/api/finance/export?kind=sales">📥 Exporter CSV/Excel</a>
          </div>
          <div style="display:flex; gap:0.5rem; flex-wrap:wrap; margin-bottom:1rem;">
            <input type="date" id="sv-start" onchange="renderSalesTable()" style="width:auto;">
            <input type="date" id="sv-end" onchange="renderSalesTable()" style="width:auto;">
            <select id="sv-method" onchange="renderSalesTable()" style="width:auto;">
              <option value="">Tous modes</option>
              ${methods.map(m => `<option value="${m}">${m}</option>`).join('')}
            </select>
            <select id="sv-cashier" onchange="renderSalesTable()" style="width:auto;">
              <option value="">Tous caissiers</option>
              ${cashiers.map(c => `<option value="${c}">${c}</option>`).join('')}
            </select>
          </div>
          <div id="sv-totals" style="display:flex; gap:0.5rem; flex-wrap:wrap; margin-bottom:0.75rem;"></div>
          <table><thead><tr><th>Ticket</th><th>Date</th><th>Caissier</th><th>Mode</th><th>Total</th><th>Action</th></tr></thead><tbody id="sv-tbody"></tbody></table>
          <div style="display:flex; justify-content:space-between; align-items:center; margin-top:0.85rem;">
            <button class="btn btn-secondary btn-sm" onclick="loadSalesView(${Math.max(0, SALES_OFFSET-100)})" ${SALES_OFFSET===0?'disabled':''}>← Précédent</button>
            <small style="color:var(--text-muted);">Affichage ${SALES_OFFSET+1} – ${SALES_OFFSET+SALES_CACHE.length}</small>
            <button class="btn btn-secondary btn-sm" onclick="loadSalesView(${SALES_OFFSET+100})" ${SALES_CACHE.length<100?'disabled':''}>Suivant →</button>
          </div>
        </div>
      `;
      renderSalesTable();
    }
    function renderSalesTable() {
      const s = document.getElementById('sv-start')?.value || '';
      const e = document.getElementById('sv-end')?.value || '';
      const m = document.getElementById('sv-method')?.value || '';
      const csh = document.getElementById('sv-cashier')?.value || '';
      const expEl = document.getElementById('sv-export-link');
      if (expEl) {
        const p = new URLSearchParams({ kind: 'sales' });
        if (s) p.set('start', s);
        if (e) p.set('end', e);
        if (m) p.set('method', m);
        if (csh) p.set('cashier', csh);
        expEl.href = '/api/finance/export?' + p.toString();
      }
      const rows = SALES_CACHE.filter(r => {
        const d = (r.ts || '').slice(0, 10);
        const ml = r.method_label || r.method;
        return (!s || d >= s) && (!e || d <= e) && (!m || ml === m) && (!csh || r.cashier_name === csh);
      });
      const byMode = {};
      rows.forEach(r => { const ml = r.method_label || r.method; byMode[ml] = (byMode[ml] || 0) + (r.total || 0); });
      const totBox = document.getElementById('sv-totals');
      if (totBox) {
        totBox.innerHTML = Object.entries(byMode).map(([k, v]) => `<span class="badge badge-info">${k} : <b>${fmtFCFA(v)}</b></span>`).join('');
      }
      const tb = document.getElementById('sv-tbody');
      if (tb) {
        tb.innerHTML = rows.map(r => `<tr><td><b>${r.receipt_no}</b></td><td>${fmtDateFR(r.ts)}</td><td>${r.cashier_name}</td><td>${r.method_label || r.method}</td><td><b>${fmtFCFA(r.total)}</b></td><td><button class="btn btn-secondary btn-sm" onclick="openReceipt(${r.id})">Ticket</button></td></tr>`).join('') || '<tr><td colspan="6">Aucune vente sur cette sélection.</td></tr>';
      }
    }

    async function loadInventoryView(filterMode='') {
      const drugs = await api('/drugs');
      window.DRUGS_INV = drugs;
      const canEdit = ['owner', 'stock', 'pharmacist', 'branch_manager'].includes(CURRENT_USER.role);
      const canImport = CURRENT_USER.role === 'owner' || hasPerm('receive');
      const canExport = ['owner', 'accountant', 'auditor'].includes(CURRENT_USER.role);
      document.getElementById('main-content').innerHTML = `
        <div class="card">
          <div class="card-title">
            <span>Stocks et Catalogue des Médicaments</span>
            <div style="display:flex; gap:0.5rem; flex-wrap:wrap;">
              ${canExport ? `<a class="btn btn-secondary btn-sm" href="/api/stock/export">📥 Export Valorisé CSV</a>` : ''}
              ${canImport ? `<button class="btn btn-secondary btn-sm" onclick="openImportStockModal()">📊 Importer Excel</button>` : ''}
              ${canEdit ? `<button class="btn btn-primary btn-sm" onclick="openDrugForm()">+ Nouveau produit</button>` : ''}
            </div>
          </div>
          <div style="display:flex; gap:0.75rem; flex-wrap:wrap; align-items:center; margin-bottom:1rem;">
            <input type="text" id="inv-q" placeholder="Rechercher par nom, DCI ou code-barres..." oninput="renderInvTable()" style="flex:2; min-width:220px;">
            <input type="text" id="inv-lot-q" placeholder="Rappel / N° de lot..." style="flex:1; min-width:160px;">
            <button class="btn btn-secondary btn-sm" onclick="searchLotRecall()">🔍 Chercher lot</button>
            <label style="display:flex; align-items:center; gap:0.4rem; white-space:nowrap; font-size:0.85rem;">
              <input type="checkbox" id="inv-low-only" ${filterMode==='low'?'checked':''} onchange="renderInvTable()" style="width:auto;"> Sous le seuil min.
            </label>
          </div>
          <div id="lot-recall-box" style="display:none; margin-bottom:1rem;"></div>
          <table>
            <thead><tr><th>Réf</th><th>Médicament (DCI)</th><th>Prix Vente</th><th>Physique</th><th>Seuil min.</th><th>Vendable</th><th>Lot FEFO</th><th>Actions</th></tr></thead>
            <tbody id="inv-tbody"></tbody>
          </table>
        </div>
        <div id="drug-modal" class="modal-overlay" style="display:none;">
          <div class="login-container" style="max-width:620px; max-height:90vh; overflow-y:auto;">
            <h3 id="dm-title" style="margin-bottom:1rem;">Fiche Médicament</h3>
            <form onsubmit="saveDrugForm(event)">
              <input type="hidden" id="dm-id">
              <div style="display:grid; grid-template-columns:1fr 1fr; gap:0.75rem; margin-bottom:0.75rem;">
                <div><label>Nom commercial</label><input id="dm-name" required></div>
                <div><label>DCI (Nom générique)</label><input id="dm-dci"></div>
                <div><label>Dosage</label><input id="dm-dosage" placeholder="500mg"></div>
                <div><label>Forme</label><input id="dm-form" placeholder="Comprimé"></div>
                <div><label>Conditionnement</label><input id="dm-pack" placeholder="Boîte de 16"></div>
                <div><label>Réf / CIP</label><input id="dm-ref"></div>
                <div><label>Code-barres</label><input id="dm-bc"></div>
                <div><label>Catégorie</label><input id="dm-cat" value="Général"></div>
                <div><label>Prix de vente (FCFA)</label><input type="number" id="dm-price" required></div>
                <div><label>Prix d'achat (FCFA)</label><input type="number" id="dm-cost" value="0"></div>
                <div><label>Prix homologué (FCFA)</label><input type="number" id="dm-app" value="0"></div>
                <div><label>Seuil alerte stock min</label><input type="number" id="dm-min" value="10"></div>
                <div><label>Régime d'ordonnance</label><select id="dm-reg"><option value="free">Libre (sans ordonnance)</option><option value="prescription">Ordonnance obligatoire</option><option value="psychotropic">Psychotrope / Stupéfiant</option></select></div>
                <div><label>Régime TVA</label><select id="dm-vat"><option value="exempt">Exonéré (Médicament)</option><option value="taxable">Taxable (Parapharmacie)</option></select></div>
              </div>
              <div style="display:flex; gap:0.5rem;">
                <button type="submit" class="btn btn-primary" style="flex:1;">Enregistrer</button>
                <button type="button" class="btn btn-secondary" onclick="document.getElementById('drug-modal').style.display='none'">Annuler</button>
              </div>
            </form>
          </div>
        </div>
      `;
      renderInvTable();
    }

    function renderInvTable() {
      const q = (document.getElementById('inv-q')?.value || '').toLowerCase();
      const lowOnly = !!document.getElementById('inv-low-only')?.checked;
      const canEdit = ['owner', 'stock', 'pharmacist', 'branch_manager'].includes(CURRENT_USER.role);
      const tb = document.getElementById('inv-tbody');
      if (!tb) return;
      tb.innerHTML = (window.DRUGS_INV || []).filter(d => {
        const matchQ = d.name.toLowerCase().includes(q) || (d.generic_name||'').toLowerCase().includes(q) || (d.barcode||'').includes(q);
        const isLow = d.physical <= (d.min_stock || 10);
        return matchQ && (!lowOnly || isLow);
      }).map(d => {
        const isLow = d.physical <= (d.min_stock || 10);
        return `
        <tr>
          <td><code>${d.ref || '-'}</code></td>
          <td><b>${d.name}</b><br><small>${d.generic_name || ''} ${d.dosage || ''}</small></td>
          <td>${fmtFCFA(d.price)}</td>
          <td><span class="badge ${isLow ? 'badge-danger' : 'badge-info'}">${d.physical}</span>${isLow ? '<br><small style="color:#dc2626; font-weight:700;">Stock faible</small>' : ''}</td>
          <td>${d.min_stock || 10}</td>
          <td>${d.sellable}</td>
          <td>${d.next_lot_no ? `${d.next_lot_no} (${d.next_expiry_fr || d.next_expiry})` : '-'}</td>
          <td style="display:flex; gap:0.3rem; flex-wrap:wrap;">
            <button class="btn btn-secondary btn-sm" onclick="viewAllLots(${d.id}, '${d.name.replace(/'/g, '')}')">Lots</button>
            <button class="btn btn-secondary btn-sm" onclick="printDrugLabel(${d.id})">🏷️ Étiquette</button>
            ${canEdit ? `<button class="btn btn-secondary btn-sm" onclick="openDrugForm(${d.id})">Modifier</button>` : ''}
          </td>
        </tr>`;
      }).join('');
    }
    async function searchLotRecall() {
      const q = (document.getElementById('inv-lot-q')?.value || '').trim();
      const box = document.getElementById('lot-recall-box');
      if (!q) { box.style.display = 'none'; return; }
      const lots = await api('/api/lots/search?q=' + encodeURIComponent(q));
      box.style.display = 'block';
      box.innerHTML = `<div style="background:#f8fafc; border:1px solid var(--border); padding:0.75rem; border-radius:8px;">
        <b>Résultats recherche lot "${q}" (${lots.length}) :</b>
        ${lots.map(l => `<div style="display:flex; justify-content:space-between; align-items:center; padding:0.35rem 0; border-bottom:1px solid var(--border);">
          <span><code>${l.lot_no}</code> — <b>${l.drug_name}</b> (Qté: ${l.qty}, Exp: ${l.expiry}, Rayon: ${l.storage_location||'Principal'}, Statut: <b>${trStatus(l.status)}</b>)</span>
          ${hasPerm('block') ? `<button class="btn btn-danger btn-sm" onclick="toggleBlockLot(${l.id}, '${l.status==='ok'?'blocked':'ok'}')">${l.status==='ok'?'Bloquer lot':'Débloquer'}</button>` : ''}
        </div>`).join('') || '<div>Aucun lot trouvé.</div>'}
      </div>`;
    }
    function printDrugLabel(drugId) {
      const d = (window.DRUGS_INV || []).find(x => x.id === drugId);
      if (!d) return;
      const code = d.barcode || d.ref || ('PC-' + String(d.id).padStart(5, '0'));
      showModalHtml('Étiquette code-barres interne', `
        <div style="border:2px dashed #334155; padding:1rem; text-align:center; border-radius:8px; margin-bottom:1rem;">
          <div style="font-weight:800; font-size:1rem;">${d.name}</div>
          <div style="font-size:0.8rem; color:var(--text-muted);">${d.dosage || ''} ${d.pack || ''}</div>
          <div style="font-family:monospace; font-size:1.35rem; letter-spacing:3px; margin:0.5rem 0; font-weight:800;">|||| ${code} ||||</div>
          <div style="font-weight:800; font-size:1.1rem; color:var(--primary-dark);">${fmtFCFA(d.price)}</div>
        </div>
        <button class="btn btn-primary" style="width:100%;" onclick="window.print()">🖨️ Imprimer l'étiquette</button>
      `);
    }

    function openDrugForm(id=null) {
      const d = id ? (window.DRUGS_INV || []).find(x => x.id === id) : {};
      document.getElementById('dm-id').value = id || '';
      document.getElementById('dm-name').value = d.name || '';
      document.getElementById('dm-dci').value = d.generic_name || '';
      document.getElementById('dm-dosage').value = d.dosage || '';
      document.getElementById('dm-form').value = d.form || '';
      document.getElementById('dm-pack').value = d.pack || '';
      document.getElementById('dm-ref').value = d.ref || '';
      document.getElementById('dm-bc').value = d.barcode || '';
      document.getElementById('dm-cat').value = d.category || 'Général';
      document.getElementById('dm-price').value = d.price || '';
      document.getElementById('dm-cost').value = d.purchase_price || 0;
      document.getElementById('dm-app').value = d.approved_price || 0;
      document.getElementById('dm-min').value = d.min_stock || 10;
      document.getElementById('dm-reg').value = d.prescription_regime || 'free';
      document.getElementById('dm-vat').value = d.vat_regime || 'exempt';
      document.getElementById('drug-modal').style.display = 'flex';
    }

    async function saveDrugForm(e) {
      e.preventDefault();
      await api('/api/drugs/upsert', 'POST', {
        id: document.getElementById('dm-id').value || null,
        name: document.getElementById('dm-name').value,
        generic_name: document.getElementById('dm-dci').value,
        dosage: document.getElementById('dm-dosage').value,
        form: document.getElementById('dm-form').value,
        pack: document.getElementById('dm-pack').value,
        ref: document.getElementById('dm-ref').value,
        barcode: document.getElementById('dm-bc').value,
        category: document.getElementById('dm-cat').value,
        price: parseInt(document.getElementById('dm-price').value),
        purchase_price: parseInt(document.getElementById('dm-cost').value || 0),
        approved_price: parseInt(document.getElementById('dm-app').value || 0),
        min_stock: parseInt(document.getElementById('dm-min').value || 10),
        prescription_regime: document.getElementById('dm-reg').value,
        vat_regime: document.getElementById('dm-vat').value
      });
      document.getElementById('drug-modal').style.display = 'none';
      loadInventoryView();
    }

    let IMPORT_PREVIEW = null;
    function openImportStockModal() {
      IMPORT_PREVIEW = null;
      showModalHtml('Importer le stock (Excel / CSV)', `
        <div id="imp-step1">
          <p style="font-size:0.88rem; color:var(--text-muted); margin-bottom:0.85rem;">
            Importez votre catalogue et vos lots initiaux depuis un fichier <b>.xlsx</b> ou <b>.csv</b> (5 Mo max).
          </p>
          <div style="margin-bottom:0.85rem;">
            <a class="btn btn-secondary btn-sm" href="/api/stock/import/template">📥 Télécharger le modèle (.xlsx)</a>
          </div>
          <div style="margin-bottom:1rem;">
            <label style="font-size:0.82rem; font-weight:600; display:block; margin-bottom:0.35rem;">Fichier à importer</label>
            <input type="file" id="imp-file" accept=".xlsx,.csv">
          </div>
          <button class="btn btn-primary" style="width:100%;" onclick="previewImportFile()">Analyser le fichier (Étape 2 : Aperçu)</button>
        </div>
        <div id="imp-step2" style="display:none;"></div>
        <div id="imp-step3" style="display:none;"></div>
      `);
    }
    async function previewImportFile() {
      const inp = document.getElementById('imp-file');
      const file = inp && inp.files && inp.files[0];
      if (!file) return showToast('Veuillez sélectionner un fichier .xlsx ou .csv.', 'error');
      if (file.size > 5 * 1024 * 1024) return showToast('Fichier trop volumineux (5 Mo max).', 'error');
      const b64 = await new Promise((resolve, reject) => {
        const rd = new FileReader();
        rd.onload = () => resolve((rd.result || '').split(',')[1] || '');
        rd.onerror = reject;
        rd.readAsDataURL(file);
      });
      const res = await api('/api/stock/import/preview', 'POST', { filename: file.name, content_b64: b64 });
      IMPORT_PREVIEW = res;
      renderImportPreview();
    }
    function renderImportPreview() {
      const p = IMPORT_PREVIEW;
      if (!p) return;
      document.getElementById('imp-step1').style.display = 'none';
      const s2 = document.getElementById('imp-step2');
      s2.style.display = 'block';
      const hasPriceConflict = (p.rows || []).some(r => r.price_conflict);
      const unkNote = (p.unknown_columns && p.unknown_columns.length)
        ? `<div style="font-size:0.8rem; color:#92400e; background:#fef3c7; padding:0.45rem 0.65rem; border-radius:6px; margin-bottom:0.65rem;">Colonnes inconnues ignorées : ${p.unknown_columns.join(', ')}</div>` : '';
      const priceBar = hasPriceConflict
        ? `<div style="display:flex; align-items:center; gap:0.5rem; margin-bottom:0.65rem; font-size:0.82rem; background:#fffbeb; padding:0.5rem 0.65rem; border-radius:6px;">
            <b>Conflit de prix de vente :</b>
            <select id="imp-price-mode" style="width:auto;" onchange="IMPORT_PREVIEW.global_price_mode=this.value">
              <option value="keep_old">Garder l'ancien prix</option>
              <option value="use_new">Prendre le nouveau prix</option>
            </select>
          </div>` : '';
      s2.innerHTML = `
        <div style="font-weight:700; font-size:0.95rem; margin-bottom:0.6rem;">
          ${p.ready_count} ligne(s) prête(s) · ${p.warning_count} avertissement(s) · ${p.error_count} erreur(s)
        </div>
        ${unkNote}${priceBar}
        <div style="max-height:300px; overflow-y:auto; border:1px solid #e2e8f0; border-radius:8px; margin-bottom:0.85rem;">
          <table style="font-size:0.78rem;">
            <thead><tr><th>Ligne</th><th>Produit</th><th>Lot</th><th>Exp.</th><th>Qté</th><th>PV</th><th>Statut</th></tr></thead>
            <tbody>${(p.rows || []).map(r => {
              const bg = r.status === 'error' ? '#fef2f2' : (r.status === 'warning' ? '#fffbeb' : '#ecfdf5');
              const fg = r.status === 'error' ? '#b91c1c' : (r.status === 'warning' ? '#92400e' : '#065f46');
              return `<tr style="background:${bg}; color:${fg};">
                <td>${r.row_num}</td><td><b>${r.name}</b></td><td>${r.lot_no}</td><td>${r.expiry_fr}</td><td>${r.qty}</td><td>${r.price}</td><td>${r.reason}</td>
              </tr>`;
            }).join('')}</tbody>
          </table>
        </div>
        <div style="display:flex; gap:0.5rem; flex-wrap:wrap;">
          <button class="btn btn-secondary btn-sm" onclick="openImportStockModal()">← Retour</button>
          ${p.error_count > 0 ? `<button class="btn btn-secondary btn-sm" onclick="downloadImportErrors()">📥 Télécharger les erreurs (.xlsx)</button>` : ''}
          <button class="btn btn-primary" style="flex:1;" ${p.valid_count===0?'disabled':''} onclick="confirmImportStock()">Importer les ${p.valid_count} ligne(s) valide(s)</button>
        </div>
      `;
    }
    async function downloadImportErrors() {
      const p = IMPORT_PREVIEW;
      if (!p) return;
      const errRows = (p.rows || []).filter(r => r.status === 'error');
      const res = await fetch('/api/stock/import/errors_xlsx', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': CSRF_TOKEN || '' },
        credentials: 'same-origin',
        body: JSON.stringify({ headers: p.headers, error_rows: errRows })
      });
      if (!res.ok) return showToast('Erreur téléchargement fichier erreurs.', 'error');
      const blob = await res.blob();
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = 'erreurs_import_stock.xlsx';
      a.click();
    }
    async function confirmImportStock() {
      const p = IMPORT_PREVIEW;
      if (!p) return;
      const gMode = document.getElementById('imp-price-mode')?.value || 'keep_old';
      const res = await api('/api/stock/import/confirm', 'POST', {
        filename: p.filename, rows: p.rows, global_price_mode: gMode
      });
      document.getElementById('imp-step2').style.display = 'none';
      const s3 = document.getElementById('imp-step3');
      s3.style.display = 'block';
      s3.innerHTML = `
        <div style="background:#ecfdf5; border:1px solid #a7f3d0; padding:1rem; border-radius:8px; margin-bottom:1rem;">
          <div style="font-weight:800; color:#065f46; font-size:1.05rem; margin-bottom:0.5rem;">✅ Import terminé avec succès</div>
          <div style="font-size:0.9rem; line-height:1.6;">
            • Produits créés : <b>${res.drugs_created}</b><br>
            • Lots ajoutés : <b>${res.lots_added}</b><br>
            • Lignes ignorées : <b>${res.ignored_count}</b><br>
            • Valeur d'achat importée : <b>${fmtFCFA(res.total_purchase_value)}</b>
          </div>
        </div>
        <button class="btn btn-primary" style="width:100%;" onclick="document.getElementById('info-modal').style.display='none'; loadInventoryView();">Fermer et voir le stock</button>
      `;
    }

    async function viewAllLots(drugId, drugName) {
      const s = await api('/stock/' + drugId);
      const canBlock = hasPerm('block');
      const canReq = hasPerm('requests') || CURRENT_USER.role === 'owner';
      const rowsHtml = (s.lots || []).map(l => `
        <div style="border:1px solid var(--border); border-radius:8px; padding:0.65rem; margin-bottom:0.5rem;">
          <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:0.4rem;">
            <div><code>${l.lot_no}</code> | Exp: <b>${l.expiry}</b> | Qté: <b>${l.qty}</b> | Statut: <span class="badge ${l.status==='ok'?'badge-success':'badge-danger'}">${trStatus(l.status)}</span></div>
            ${canBlock ? `<button class="btn btn-${l.status==='ok'?'danger':'secondary'} btn-sm" onclick="toggleBlockLot(${l.id}, '${l.status==='ok'?'blocked':'ok'}', ${drugId}, '${drugName.replace(/'/g,'')}')">${l.status==='ok'?'Bloquer (rappel/doute)':'Débloquer'}</button>` : ''}
          </div>
          <div style="display:flex; gap:0.4rem; margin-top:0.45rem; align-items:center;">
            <input id="loc-${l.id}" value="${(l.storage_location||'Rayon Principal').replace(/"/g,'&quot;')}" placeholder="Emplacement" style="flex:1;">
            <button class="btn btn-secondary btn-sm" onclick="saveLotLoc(${l.id})">Emplacement</button>
          </div>
          ${canReq ? `
          <div style="display:flex; gap:0.4rem; margin-top:0.45rem; align-items:center; flex-wrap:wrap;">
            <select id="adj-code-${l.id}" style="width:110px;"><option value="casse">Casse</option><option value="vol">Vol</option><option value="erreur">Erreur</option><option value="perime">Périmé</option></select>
            <input type="number" id="adj-delta-${l.id}" placeholder="-1" style="width:70px;">
            <input type="text" id="adj-note-${l.id}" placeholder="Motif obligatoire..." style="flex:1;">
            <button class="btn btn-primary btn-sm" onclick="requestLotAdj(${l.id})">Demander ajust.</button>
          </div>` : ''}
        </div>
      `).join('') || '<p>Aucun lot enregistré.</p>';
      showModalHtml(`Lots — ${drugName}`, rowsHtml);
    }
    async function toggleBlockLot(lotId, status, drugId=null, drugName='') {
      await api('/api/lots/block', 'POST', { lot_id: lotId, status, reason: status==='ok'?'':'Blocage qualité / rappel' });
      showToast(status==='ok' ? 'Lot débloqué.' : 'Lot bloqué (exclu des ventes).', 'success');
      if (drugId) viewAllLots(drugId, drugName); else searchLotRecall();
    }
    async function saveLotLoc(lotId) {
      const loc = document.getElementById('loc-' + lotId).value.trim();
      await api('/api/lots/location', 'POST', { lot_id: lotId, storage_location: loc });
      showToast('Emplacement mis à jour : ' + loc, 'success');
    }
    async function requestLotAdj(lotId) {
      const delta = parseInt(document.getElementById('adj-delta-' + lotId).value);
      const code = document.getElementById('adj-code-' + lotId).value;
      const note = document.getElementById('adj-note-' + lotId).value.trim();
      if (!delta || !note) return showToast('Quantité (+/-) et motif obligatoires.', 'error');
      await api('/api/stock/adjustment_request', 'POST', { lot_id: lotId, qty_delta: delta, reason_code: code, note });
      showToast("Demande d'ajustement envoyée au titulaire pour approbation.", 'success');
      document.getElementById('info-modal').style.display = 'none';
    }

    async function loadPurchaseOrdersModule() {
      const [sugs, pos] = await Promise.all([api('/api/purchase_orders/suggestions'), api('/api/purchase_orders')]);
      document.getElementById('main-content').innerHTML = `
        <div class="card">
          <div class="card-title">Nouveau Bon de Commande Fournisseur</div>
          <div style="display:grid; grid-template-columns:1fr 1fr auto; gap:0.65rem; margin-bottom:1rem;">
            <select id="po-sup">
              <option value="Laborex Cameroun">Laborex Cameroun</option>
              <option value="UbiPharm Cameroun">UbiPharm Cameroun</option>
              <option value="CENAME">CENAME</option>
              <option value="Kopharma">Kopharma</option>
            </select>
            <input id="po-notes" placeholder="Observations commande...">
            <button class="btn btn-primary" onclick="submitPurchaseOrder()">Créer Bon de Commande</button>
          </div>
          <table>
            <thead><tr><th>Produit</th><th>Stock actuel</th><th>Seuil min.</th><th>Ventes 30j</th><th>Qté à commander</th><th>PU Achat</th></tr></thead>
            <tbody>${sugs.map(s=>`
              <tr>
                <td><b>${s.name}</b></td>
                <td><span class="badge ${s.sellable<=s.min_stock?'badge-danger':'badge-info'}">${s.sellable}</span></td>
                <td>${s.min_stock}</td>
                <td>${s.sold_30d}</td>
                <td><input type="number" min="0" id="poq-${s.drug_id}" value="${s.suggested_qty}" style="width:85px;"></td>
                <td>${fmtFCFA(s.unit_cost)}</td>
              </tr>
            `).join('') || '<tr><td colspan="6">Tous les stocks sont au-dessus du seuil.</td></tr>'}</tbody>
          </table>
        </div>
        <div class="card">
          <div class="card-title">Bons de Commande émis</div>
          <table>
            <thead><tr><th>N° BC</th><th>Date</th><th>Fournisseur</th><th>Montant</th><th>Actions</th></tr></thead>
            <tbody>${pos.map(p=>`
              <tr>
                <td><b>${p.po_no}</b></td>
                <td>${p.ts_fr}</td>
                <td>${p.sup_label}</td>
                <td>${fmtFCFA(p.total_amount)}</td>
                <td style="display:flex; gap:0.4rem; flex-wrap:wrap;">
                  <button class="btn btn-secondary btn-sm" onclick="prefillFromPO(${p.id})">Réceptionner</button>
                  <a class="btn btn-secondary btn-sm" target="_blank" href="https://wa.me/?text=${encodeURIComponent('Bon de commande ' + p.po_no + ' (' + p.sup_label + ') - Total: ' + fmtFCFA(p.total_amount))}">WhatsApp</a>
                  <button class="btn btn-secondary btn-sm" onclick="window.print()">PDF</button>
                </td>
              </tr>
            `).join('') || '<tr><td colspan="5">Aucun bon de commande.</td></tr>'}</tbody>
          </table>
        </div>
      `;
      window._PO_SUGS = sugs;
      window._PO_LIST = pos;
    }
    async function submitPurchaseOrder() {
      const sugs = window._PO_SUGS || [];
      const items = [];
      for (const s of sugs) {
        const q = parseInt(document.getElementById('poq-' + s.drug_id)?.value || 0);
        if (q > 0) items.push({ drug_id: s.drug_id, qty: q, unit_cost: s.unit_cost });
      }
      if (!items.length) return showToast('Saisissez au moins une quantité > 0.', 'error');
      const res = await api('/api/purchase_orders/create', 'POST', {
        supplier_name: document.getElementById('po-sup').value,
        notes: document.getElementById('po-notes').value.trim(),
        items
      });
      showToast(`Bon de commande ${res.po_no} créé (${fmtFCFA(res.total_amount)}).`, 'success');
      loadPurchaseOrdersModule();
    }
    function prefillFromPO(poId) {
      const po = (window._PO_LIST || []).find(x => x.id === poId);
      if (!po) return;
      RECEPTION_LINES = (po.lines || []).map(ln => ({
        drug_id: ln.drug_id, lot_no: '', expiry: '2027-12', qty: ln.qty_ordered, purchase_cost: ln.unit_cost, condition: 'ok'
      }));
      loadSupplierReceptionModule();
      showToast(`Lignes pré-remplies depuis ${po.po_no}. Vérifiez les manquants éventuels.`, 'info');
    }

    async function loadDestructionModule() {
      const data = await api('/api/quarantine/destruction');
      const lots = data.eligible_lots || [];
      const pvs = data.reports || [];
      document.getElementById('main-content').innerHTML = `
        <div class="card">
          <div class="card-title">Mise en Quarantaine & Destruction des Périmés</div>
          <table>
            <thead><tr><th>Sélection</th><th>Médicament</th><th>Lot</th><th>Exp.</th><th>Qté</th><th>Valeur achat</th></tr></thead>
            <tbody>${lots.map(l=>`
              <tr>
                <td><input type="checkbox" class="pv-chk" value="${l.id}" style="width:auto;"></td>
                <td><b>${l.drug_name}</b></td>
                <td><code>${l.lot_no}</code></td>
                <td>${l.expiry_fr || l.expiry}</td>
                <td>${l.qty}</td>
                <td>${fmtFCFA(l.qty * (l.purchase_price || 0))}</td>
              </tr>
            `).join('') || '<tr><td colspan="6">Aucun lot périmé ou bloqué en stock positif.</td></tr>'}</tbody>
          </table>
          ${lots.length ? `
          <div style="display:flex; gap:0.5rem; margin-top:1rem;">
            <input id="pv-notes" placeholder="Motif / Observations destruction..." style="flex:1;">
            <button class="btn btn-danger" onclick="submitDestructionPV()">Mettre en quarantaine & Générer PV</button>
          </div>` : ''}
        </div>
        <div class="card">
          <div class="card-title">Procès-Verbaux de Destruction</div>
          <table>
            <thead><tr><th>N° PV</th><th>Date</th><th>Valeur achat</th><th>Statut</th><th>Action</th></tr></thead>
            <tbody>${pvs.map(p=>`
              <tr>
                <td><b>${p.pv_number}</b></td>
                <td>${p.created_at_fr}</td>
                <td>${fmtFCFA(p.total_purchase_value)}</td>
                <td><span class="badge ${p.status==='approved'?'badge-success':'badge-warning'}">${trStatus(p.status)}</span></td>
                <td><button class="btn btn-secondary btn-sm" onclick="window.print()">🖨️ Imprimer PV</button></td>
              </tr>
            `).join('') || '<tr><td colspan="5">Aucun PV généré.</td></tr>'}</tbody>
          </table>
        </div>
      `;
    }
    async function submitDestructionPV() {
      const lot_ids = Array.from(document.querySelectorAll('.pv-chk:checked')).map(c => parseInt(c.value));
      if (!lot_ids.length) return showToast('Sélectionnez au moins un lot.', 'error');
      const res = await api('/api/quarantine/destruction', 'POST', {
        lot_ids, notes: document.getElementById('pv-notes')?.value || ''
      });
      showToast(`PV ${res.pv_number} généré et transmis au titulaire.`, 'success');
      loadDestructionModule();
    }

    async function loadSupplierReturnsModule() {
      const [rets, lots] = await Promise.all([api('/api/returns_supplier'), api('/api/lots/search')]);
      document.getElementById('main-content').innerHTML = `
        <div class="card">
          <div class="card-title">Nouveau Retour Fournisseur (Non conforme / Endommagé)</div>
          <form onsubmit="submitSupplierReturn(event)" style="display:grid; grid-template-columns:1fr 1fr 1fr 1fr auto; gap:0.5rem;">
            <input id="sr-sup" placeholder="Fournisseur" value="Laborex Cameroun" required>
            <input id="sr-bl" placeholder="N° BL origine">
            <select id="sr-lot">${lots.map(l=>`<option value="${l.id}" data-cost="${l.purchase_price||0}" data-name="${l.drug_name}">${l.drug_name} (${l.lot_no} — Qté:${l.qty})</option>`).join('')}</select>
            <input type="number" id="sr-qty" min="1" value="1" required>
            <button type="submit" class="btn btn-primary">Enregistrer retour</button>
          </form>
        </div>
        <div class="card">
          <div class="card-title">Suivi des Retours & Avoirs Fournisseurs</div>
          <table>
            <thead><tr><th>Date</th><th>Fournisseur</th><th>BL</th><th>Montant</th><th>Avoir</th><th>Action</th></tr></thead>
            <tbody>${rets.map(r=>`
              <tr>
                <td>${r.created_at_fr}</td>
                <td><b>${r.supplier_name}</b></td>
                <td>${r.bl_number || '-'}</td>
                <td>${fmtFCFA(r.total_amount)}</td>
                <td><span class="badge ${r.credit_note_status==='received'?'badge-success':'badge-warning'}">${r.credit_note_status==='received'?'Avoir reçu':'En attente'}</span></td>
                <td>${r.credit_note_status==='expected' ? `<button class="btn btn-secondary btn-sm" onclick="markReturnCredit(${r.id})">Marquer avoir reçu</button>` : (r.credit_note_ref || '✓')}</td>
              </tr>
            `).join('') || '<tr><td colspan="6">Aucun retour fournisseur.</td></tr>'}</tbody>
          </table>
        </div>
      `;
    }
    async function submitSupplierReturn(e) {
      e.preventDefault();
      const sel = document.getElementById('sr-lot');
      const opt = sel.options[sel.selectedIndex];
      const qty = parseInt(document.getElementById('sr-qty').value);
      const cost = parseInt(opt?.dataset.cost || 0);
      await api('/api/returns_supplier/create', 'POST', {
        supplier_name: document.getElementById('sr-sup').value.trim(),
        bl_number: document.getElementById('sr-bl').value.trim(),
        items: [{ lot_id: parseInt(sel.value), drug_name: opt?.dataset.name || '', qty, unit_cost: cost }]
      });
      showToast('Retour fournisseur enregistré et stock déduit.', 'success');
      loadSupplierReturnsModule();
    }
    async function markReturnCredit(id) {
      await api('/api/returns_supplier/credit', 'POST', { return_id: id, status: 'received', credit_note_ref: 'AV-' + id });
      showToast('Avoir fournisseur marqué reçu.', 'success');
      loadSupplierReturnsModule();
    }

    async function loadPsychotropicsView() {
      const rows = await api('/api/psychotropics');
      document.getElementById('main-content').innerHTML = `
        <div class="card">
          <div class="card-title">
            <span>Ordonnancier des Psychotropes & Stupéfiants</span>
            <a class="btn btn-secondary btn-sm" href="/api/psychotropics/export">📥 Exporter CSV (Inspection)</a>
          </div>
          <table>
            <thead><tr><th>Date</th><th>N° Ordonnancier</th><th>Patient</th><th>Médecin</th><th>Médicament</th><th>Lot</th><th>Qté</th><th>Ticket</th></tr></thead>
            <tbody>${rows.map(r=>`<tr><td>${r.ts_fr}</td><td><b>${r.register_no}</b></td><td>${r.patient_name}</td><td>${r.doctor_name}</td><td>${r.drug_name}</td><td>${r.lot_no}</td><td>${r.qty}</td><td>${r.receipt_no}</td></tr>`).join('') || '<tr><td colspan="8" style="text-align:center;">Aucune délivrance enregistrée.</td></tr>'}</tbody>
          </table>
        </div>
      `;
    }

    async function loadInsurancesView() {
      const [ins, rec] = await Promise.all([api('/api/insurers'), api('/api/insurers/receivables')]);
      const isOwner = CURRENT_USER.role === 'owner';
      document.getElementById('main-content').innerHTML = `
        ${isOwner ? `
        <div class="card" style="max-width:750px;">
          <div class="card-title">Nouvel Organisme Payeur (Assurance / Mutuelle)</div>
          <form onsubmit="addInsurer(event)" style="display:grid; grid-template-columns:2fr 1fr 1fr auto; gap:0.5rem;">
            <input id="ins-name" placeholder="Nom assureur (Activa, Allianz...)" required>
            <input type="number" id="ins-pct" value="80" placeholder="% Prise en charge" required>
            <input id="ins-tel" placeholder="Téléphone">
            <button type="submit" class="btn btn-primary">Ajouter</button>
          </form>
        </div>` : ''}
        <div class="card">
          <div class="card-title">
            <span>Créances Assurances & Ancienneté</span>
            <a class="btn btn-secondary btn-sm" href="/api/finance/export?kind=receivables">📥 Exporter CSV</a>
          </div>
          <table>
            <thead><tr><th>Date</th><th>Assureur</th><th>Ticket</th><th>Part Assureur</th><th>Ancienneté</th><th>Statut</th><th>Action</th></tr></thead>
            <tbody>${rec.map(r=>`
              <tr>
                <td>${r.ts_fr}</td>
                <td><b>${r.insurer_name}</b></td>
                <td>${r.receipt_no}</td>
                <td><b>${fmtFCFA(r.insurer_part)}</b></td>
                <td>${r.bucket} (${r.age_days} j)</td>
                <td><span class="badge ${r.insurer_paid?'badge-success':(r.insurer_billed?'badge-info':'badge-warning')}">${r.status_label || (r.insurer_paid?'Payée':'À facturer')}</span>${r.insurer_paid_ref ? `<br><small>Réf: ${r.insurer_paid_ref}</small>` : ''}</td>
                <td style="display:flex; gap:0.35rem;">
                  ${!r.insurer_billed && !r.insurer_paid ? `<button class="btn btn-secondary btn-sm" onclick="markInsBilled(${r.id})">Facturer</button>` : ''}
                  ${!r.insurer_paid ? `<button class="btn btn-primary btn-sm" onclick="openPayInsModal(${r.id})">Marquer payée</button>` : '✓'}
                </td>
              </tr>
            `).join('') || '<tr><td colspan="7" style="text-align:center;">Aucune créance en cours.</td></tr>'}</tbody>
          </table>
        </div>
      `;
    }
    async function addInsurer(e) {
      e.preventDefault();
      await api('/api/insurers/create', 'POST', { name: document.getElementById('ins-name').value, default_coverage_pct: parseInt(document.getElementById('ins-pct').value), phone: document.getElementById('ins-tel').value });
      loadInsurancesView();
    }
    async function markInsBilled(saleId) {
      await api('/api/insurers/mark_billed', 'POST', { sale_id: saleId });
      showToast('Créance marquée facturée.', 'success');
      loadInsurancesView();
    }
    function openPayInsModal(saleId) {
      showModalHtml('Enregistrer le règlement assurance', `
        <form onsubmit="submitPayIns(event, ${saleId})" style="display:flex; flex-direction:column; gap:0.65rem;">
          <div><label>Référence virement / chèque</label><input id="ip-ref" placeholder="VIR-2026-..." required></div>
          <div><label>Date de paiement</label><input type="date" id="ip-date" value="${new Date().toISOString().slice(0,10)}" required></div>
          <button type="submit" class="btn btn-primary">Valider le règlement</button>
        </form>
      `);
    }
    async function submitPayIns(e, saleId) {
      e.preventDefault();
      await api('/api/insurers/mark_paid', 'POST', {
        sale_id: saleId,
        paid_ref: document.getElementById('ip-ref').value.trim(),
        paid_date: document.getElementById('ip-date').value
      });
      document.getElementById('info-modal').style.display = 'none';
      showToast('Créance marquée payée.', 'success');
      loadInsurancesView();
    }

    async function loadPatientsView() {
      const prescs = await api('/prescriptions');
      document.getElementById('main-content').innerHTML = `<div class="card"><div class="card-title">Patients & Ordonnances</div><table><thead><tr><th>Patient</th><th>Médecin</th><th>Médicament</th><th>Posologie</th><th>Renouvellements</th><th>Statut</th></tr></thead><tbody>${prescs.map(p=>`<tr><td><b>${p.customer_name}</b></td><td>${p.doctor}</td><td>${p.drug_name}</td><td>${p.posology}</td><td>${p.refills_left}</td><td><span class="badge badge-info">${trStatus(p.status)}</span></td></tr>`).join('')}</tbody></table></div>`;
    }

    let EXPENSES_CACHE = [];
    async function loadFinanceView(period='month', start='', end='') {
      const qs = period === 'custom' && start && end ? `period=custom&start=${start}&end=${end}` : `period=${period}`;
      const [f, exps] = await Promise.all([api('/api/finance/pnl?' + qs), api('/api/expenses')]);
      EXPENSES_CACHE = exps || [];
      const warn = f.incomplete_cost_data ? `<div style="background:#fef3c7; border:1px solid #f59e0b; color:#92400e; padding:0.75rem 1rem; border-radius:8px; margin-bottom:1rem; font-size:0.85rem;">⚠️ <b>Données incomplètes</b> : ${f.missing_cost_lines_count} ligne(s) vendue(s) n'ont pas de coût d'achat renseigné.</div>` : '';
      const periodLabel = period === 'all' ? `depuis le ${fmtDateFR(f.start_date)} jusqu'au ${fmtDateFR(f.end_date)}` : `du ${fmtDateFR(f.start_date)} au ${fmtDateFR(f.end_date)}`;
      document.getElementById('main-content').innerHTML = `
        <div class="card">
          <div class="card-title">
            <span>Finances & Compte de Résultat (${periodLabel})</span>
            <div style="display:flex; gap:0.4rem; flex-wrap:wrap; align-items:center;">
              <select id="fin-period" onchange="onFinPeriodChange(this.value)" style="width:auto;">
                <option value="today" ${period==='today'?'selected':''}>Aujourd'hui</option>
                <option value="7d" ${period==='7d'?'selected':''}>7 derniers jours</option>
                <option value="month" ${period==='month'?'selected':''}>Ce mois</option>
                <option value="prev_month" ${period==='prev_month'?'selected':''}>Mois précédent</option>
                <option value="all" ${period==='all'?'selected':''}>Tout l'historique</option>
                <option value="custom" ${period==='custom'?'selected':''}>Période personnalisée</option>
              </select>
              <input type="date" id="fin-start" value="${start || f.start_date}" style="width:auto; display:${period==='custom'?'inline-block':'none'};">
              <input type="date" id="fin-end" value="${end || f.end_date}" style="width:auto; display:${period==='custom'?'inline-block':'none'};">
              <button class="btn btn-secondary btn-sm" id="fin-apply" style="display:${period==='custom'?'inline-flex':'none'};" onclick="loadFinanceView('custom', document.getElementById('fin-start').value, document.getElementById('fin-end').value)">Appliquer</button>
              <button class="btn btn-secondary btn-sm" onclick="window.print()">🖨️ PDF</button>
              <a class="btn btn-secondary btn-sm" href="/api/finance/export?kind=pnl&${qs}">📥 Excel/CSV</a>
              <a class="btn btn-secondary btn-sm" href="/api/finance/export/syscohada">📘 SYSCOHADA</a>
            </div>
          </div>
          ${warn}
          <div class="kpi-grid">
            <div class="kpi-card"><div class="kpi-label">Chiffre d'affaires</div><div class="kpi-val">${fmtFCFA(f.total_revenue)}</div><div class="kpi-sub">Exonéré : ${fmtFCFA(f.exempt_revenue)} • Taxable : ${fmtFCFA(f.taxable_revenue)}</div></div>
            <div class="kpi-card sec"><div class="kpi-label">Coût d'achat produits vendus</div><div class="kpi-val">${fmtFCFA(f.cogs)}</div><div class="kpi-sub">TVA collectée (${f.vat_rate}%) : ${fmtFCFA(f.vat_collected)}</div></div>
            <div class="kpi-card"><div class="kpi-label">Marge brute (${f.gross_margin_pct} %)</div><div class="kpi-val">${fmtFCFA(f.gross_profit)}</div><div class="kpi-sub">Charges déduites : ${fmtFCFA(f.operating_expenses)} · <i>${f.expense_rule_label || ''}</i></div></div>
            <div class="kpi-card dng"><div class="kpi-label">Résultat net</div><div class="kpi-val">${fmtFCFA(f.net_profit)}</div><div class="kpi-sub">${period==='month' && f.projected_month_net_profit !== undefined ? `Résultat estimé fin de mois : <b>${fmtFCFA(f.projected_month_net_profit)}</b> · ` : ''}Valeur stock achat : ${fmtFCFA(f.inventory_valuation)}</div></div>
          </div>
        </div>
        <div class="card">
          <div class="card-title">
            <span>Charges d'Exploitation</span>
            <a class="btn btn-secondary btn-sm" href="/api/finance/export?kind=expenses">📥 Export Charges CSV</a>
          </div>
          <form onsubmit="submitExpense(event)" style="display:grid; grid-template-columns:1fr 1fr 1fr 1fr 1fr 1fr auto; gap:0.5rem; margin-bottom:1rem; align-items:end;">
            <div><label style="font-size:0.75rem;">Catégorie</label><select id="exp-cat">
              <option value="Loyer">Loyer</option>
              <option value="Salaires">Salaires</option>
              <option value="Charges sociales / CNPS">Charges sociales / CNPS</option>
              <option value="Électricité / ENEO">Électricité / ENEO</option>
              <option value="Carburant groupe">Carburant groupe</option>
              <option value="Gardiennage">Gardiennage</option>
              <option value="Internet">Internet</option>
              <option value="Abonnement logiciel">Abonnement logiciel</option>
              <option value="Impôts & taxes">Impôts & taxes</option>
              <option value="Autres">Autres charges</option>
            </select></div>
            <div><label style="font-size:0.75rem;">Fréquence</label><select id="exp-freq"><option value="ponctuelle">Ponctuelle</option><option value="mensuelle">Mensuelle</option></select></div>
            <div><label style="font-size:0.75rem;">Début</label><input type="date" id="exp-start" value="${new Date().toISOString().slice(0,10)}"></div>
            <div><label style="font-size:0.75rem;">Fin (optionnel)</label><input type="date" id="exp-end"></div>
            <div><label style="font-size:0.75rem;">Montant FCFA</label><input type="number" id="exp-amt" placeholder="Montant FCFA" min="1" required></div>
            <div><label style="font-size:0.75rem;">Libellé</label><input id="exp-desc" placeholder="Libellé" required></div>
            <button type="submit" class="btn btn-primary">Enregistrer</button>
          </form>
          <table>
            <thead><tr><th>Début / Date</th><th>Fin</th><th>Catégorie</th><th>Libellé</th><th>Fréquence</th><th>Montant</th><th>Actions</th></tr></thead>
            <tbody>${EXPENSES_CACHE.map(e => `
              <tr>
                <td>${e.start_date ? fmtDateFR(e.start_date) : (e.date_fr || fmtDateFR(e.ts))}</td>
                <td>${e.end_date ? fmtDateFR(e.end_date) : '-'}</td>
                <td><b>${e.category}</b></td>
                <td>${e.description || '-'}</td>
                <td>${(e.frequency||'').toLowerCase()==='mensuelle'?'Mensuelle':'Ponctuelle'}</td>
                <td><b>${fmtFCFA(e.amount)}</b></td>
                <td style="display:flex; gap:0.35rem;">
                  <button class="btn btn-secondary btn-sm" onclick="editExpenseModal(${e.id})">Modifier</button>
                  <button class="btn btn-danger btn-sm" onclick="deleteExpense(${e.id})">Supprimer</button>
                </td>
              </tr>
            `).join('') || '<tr><td colspan="7">Aucune charge enregistrée.</td></tr>'}</tbody>
          </table>
        </div>
      `;
    }
    function onFinPeriodChange(val) {
      if (val === 'custom') {
        document.getElementById('fin-start').style.display = 'inline-block';
        document.getElementById('fin-end').style.display = 'inline-block';
        document.getElementById('fin-apply').style.display = 'inline-flex';
      } else {
        loadFinanceView(val);
      }
    }
    function editExpenseModal(id) {
      const e = EXPENSES_CACHE.find(x => x.id === id);
      if (!e) return;
      showModalHtml('Modifier la charge', `
        <form onsubmit="saveEditExpense(event, ${id})" style="display:flex; flex-direction:column; gap:0.65rem;">
          <div><label>Catégorie</label><input id="ee-cat" value="${(e.category||'').replace(/"/g,'&quot;')}" required></div>
          <div><label>Libellé</label><input id="ee-desc" value="${(e.description||'').replace(/"/g,'&quot;')}" required></div>
          <div><label>Fréquence</label><select id="ee-freq"><option value="ponctuelle" ${e.frequency==='ponctuelle'?'selected':''}>Ponctuelle</option><option value="mensuelle" ${e.frequency==='mensuelle'?'selected':''}>Mensuelle</option></select></div>
          <div style="display:grid; grid-template-columns:1fr 1fr; gap:0.5rem;">
            <div><label>Date de début</label><input type="date" id="ee-start" value="${(e.start_date||e.ts||'').slice(0,10)}"></div>
            <div><label>Date de fin (optionnel)</label><input type="date" id="ee-end" value="${(e.end_date||'').slice(0,10)}"></div>
          </div>
          <div><label>Montant (FCFA)</label><input type="number" id="ee-amt" value="${e.amount}" min="1" required></div>
          <button type="submit" class="btn btn-primary">Enregistrer</button>
        </form>
      `);
    }
    async function saveEditExpense(ev, id) {
      ev.preventDefault();
      await api('/api/expenses/update', 'POST', {
        expense_id: id,
        category: document.getElementById('ee-cat').value.trim(),
        description: document.getElementById('ee-desc').value.trim(),
        frequency: document.getElementById('ee-freq').value,
        start_date: document.getElementById('ee-start').value || null,
        end_date: document.getElementById('ee-end').value || '',
        amount: parseInt(document.getElementById('ee-amt').value)
      });
      document.getElementById('info-modal').style.display = 'none';
      showToast('Charge modifiée.', 'success');
      loadFinanceView('month');
    }
    async function deleteExpense(id) {
      await api('/api/expenses/delete', 'POST', { expense_id: id });
      showToast('Charge supprimée.', 'success');
      loadFinanceView('month');
    }
    async function submitExpense(e) {
      e.preventDefault();
      await api('/api/expenses/create', 'POST', {
        category: document.getElementById('exp-cat').value,
        frequency: document.getElementById('exp-freq').value,
        start_date: document.getElementById('exp-start').value || null,
        end_date: document.getElementById('exp-end').value || '',
        amount: parseInt(document.getElementById('exp-amt').value),
        description: document.getElementById('exp-desc').value
      });
      loadFinanceView('month');
    }

    async function loadAuditView(dateF='', userF='', actF='') {
      const a = await api(`/api/audit?date=${encodeURIComponent(dateF)}&user=${encodeURIComponent(userF)}&action=${encodeURIComponent(actF)}`);
      document.getElementById('main-content').innerHTML = `
        <div class="card">
          <div class="card-title">
            <span>Sécurité, Anomalies & Journal d'Audit</span>
            <div style="display:flex; gap:0.5rem;">
              <input type="date" id="aud-date" value="${dateF}" onchange="loadAuditView(this.value)" style="width:auto;">
              <input id="aud-user" value="${userF}" placeholder="Filtrer utilisateur..." onchange="loadAuditView(document.getElementById('aud-date').value, this.value)" style="width:150px;">
            </div>
          </div>
          ${a.anomalies.length ? `<div style="margin-bottom:1rem;">${a.anomalies.map(x=>`<span class="badge badge-danger" style="margin-right:0.5rem;">⚠️ ${x.type} : ${x.detail}</span>`).join('')}</div>` : '<div style="margin-bottom:1rem; color:var(--primary-dark);">✅ Aucune anomalie critique détectée.</div>'}
          <table>
            <thead><tr><th>Date & Heure</th><th>Employé</th><th>Action</th><th>Détails</th></tr></thead>
            <tbody>${a.logs.map(l=>`<tr><td>${l.ts_fr}</td><td><b>${l.username||'Système'}</b></td><td><span class="badge badge-info">${l.action_label}</span></td><td>${l.detail_text}</td></tr>`).join('') || '<tr><td colspan="4" style="text-align:center;">Aucun événement.</td></tr>'}</tbody>
          </table>
        </div>
      `;
    }

    async function loadBranchesView() {
      const b = await api('/api/branches');
      document.getElementById('main-content').innerHTML = `<div class="card"><div class="card-title">Succursales de l'Organisation</div><table><thead><tr><th>Nom</th><th>Ville</th><th>Adresse</th><th>Statut</th></tr></thead><tbody>${b.map(x=>`<tr><td><b>${x.name}</b></td><td>${x.city}</td><td>${x.address}</td><td><span class="badge badge-success">Actif</span></td></tr>`).join('')}</tbody></table></div>`;
    }

    async function loadUsersView() {
      const u = await api('/users');
      document.getElementById('main-content').innerHTML = `
        <div class="card" style="max-width:850px;">
          <div class="card-title">Ajouter un Employé</div>
          <form onsubmit="createEmp(event)" style="display:grid; grid-template-columns:1fr 1fr 1fr 1fr auto; gap:0.5rem;">
            <input id="u-uname" placeholder="Identifiant" required>
            <input id="u-fname" placeholder="Nom complet" required>
            <input type="password" id="u-pw" placeholder="Mot de passe (≥8 car.)" required>
            <select id="u-role"><option value="cashier">Caissier</option><option value="stock">Magasinier</option><option value="pharmacist">Pharmacien</option><option value="accountant">Comptable</option></select>
            <button type="submit" class="btn btn-primary">Créer</button>
          </form>
        </div>
        <div class="card">
          <div class="card-title">Personnel & Rôles de l'Officine</div>
          <table>
            <thead><tr><th>Identifiant</th><th>Nom</th><th>Rôle</th><th>Statut</th><th>Actions</th></tr></thead>
            <tbody>${u.map(x=>`
              <tr>
                <td><b>${x.username}</b></td>
                <td>${x.full_name}</td>
                <td><span class="badge badge-info">${trRole(x.role)}</span></td>
                <td><span class="badge ${x.active?'badge-success':'badge-danger'}">${x.active?'Actif':'Désactivé'}</span></td>
                <td>
                  ${x.id !== CURRENT_USER.id ? `
                    <button class="btn btn-secondary btn-sm" onclick="toggleEmp(${x.id}, ${x.active?0:1})">${x.active?'Désactiver':'Activer'}</button>
                    <button class="btn btn-secondary btn-sm" onclick="resetEmpPw(${x.id})">Réinit. MDP</button>
                  ` : '<small>Compte actuel</small>'}
                </td>
              </tr>`).join('')}
            </tbody>
          </table>
        </div>
      `;
    }
    async function createEmp(e) {
      e.preventDefault();
      await api('/user/create', 'POST', { username: document.getElementById('u-uname').value, full_name: document.getElementById('u-fname').value, password: document.getElementById('u-pw').value, role: document.getElementById('u-role').value });
      loadUsersView();
    }
    async function toggleEmp(id, active) {
      await api('/user/toggle_active', 'POST', { user_id: id, active });
      loadUsersView();
    }
    function resetEmpPw(id) {
      showModalHtml('Réinitialiser le mot de passe', `
        <form onsubmit="saveResetPw(event, ${id})" style="display:flex; flex-direction:column; gap:0.65rem;">
          <div><label>Nouveau mot de passe (min 8 caractères en production)</label><input type="password" id="rp-pw" required minlength="6"></div>
          <button type="submit" class="btn btn-primary">Mettre à jour</button>
        </form>
      `);
    }
    async function saveResetPw(e, id) {
      e.preventDefault();
      const pw = document.getElementById('rp-pw').value;
      await api('/api/users/update', 'POST', { user_id: id, new_password: pw });
      document.getElementById('info-modal').style.display = 'none';
      showToast('Mot de passe mis à jour.', 'success');
    }

    async function loadSettingsView() {
      const s = await api('/api/settings');
      const p = await api('/api/ping').catch(() => ({ version: '?', commit: '?' }));
      document.getElementById('main-content').innerHTML = `
        <div class="card" style="max-width:780px;">
          <div class="card-title">
            <span>Paramètres de l'Officine</span>
            <span class="badge badge-info">Build ${p.version || ''} (${p.commit || ''})</span>
          </div>
          <form onsubmit="saveSet(event)">
            <div style="display:grid; grid-template-columns:1fr 1fr; gap:0.75rem; margin-bottom:0.75rem;">
              <div><label style="font-size:0.8rem;font-weight:600;">Nom de la pharmacie</label><input id="s-name" value="${s.name||''}" required></div>
              <div><label style="font-size:0.8rem;font-weight:600;">Ville</label><input id="s-city" value="${s.city||'Douala'}"></div>
              <div><label style="font-size:0.8rem;font-weight:600;">Adresse complète</label><input id="s-addr" value="${s.address||''}"></div>
              <div><label style="font-size:0.8rem;font-weight:600;">Téléphone</label><input id="s-phone" value="${s.phone||''}"></div>
              <div><label style="font-size:0.8rem;font-weight:600;">WhatsApp</label><input id="s-wa" value="${s.whatsapp||''}"></div>
              <div><label style="font-size:0.8rem;font-weight:600;">E-mail</label><input id="s-email" value="${s.email||''}"></div>
              <div><label style="font-size:0.8rem;font-weight:600;">Pharmacien titulaire</label><input id="s-owner" value="${s.owner_name||''}"></div>
              <div><label style="font-size:0.8rem;font-weight:600;">N° d'inscription à l'Ordre</label><input id="s-ordre" value="${s.ordre_no||''}"></div>
              <div><label style="font-size:0.8rem;font-weight:600;">N° Autorisation d'ouverture</label><input id="s-auth" value="${s.opening_auth||''}"></div>
              <div><label style="font-size:0.8rem;font-weight:600;">NIU (Numéro fiscal)</label><input id="s-niu" value="${s.tax_id||''}"></div>
              <div><label style="font-size:0.8rem;font-weight:600;">Horaires d'ouverture</label><input id="s-hours" value="${s.opening_hours||'07h30 - 21h00'}"></div>
              <div><label style="font-size:0.8rem;font-weight:600;">Format ticket</label><select id="s-fmt"><option value="80mm" ${s.receipt_format==='80mm'?'selected':''}>80 mm</option><option value="58mm" ${s.receipt_format==='58mm'?'selected':''}>58 mm</option></select></div>
              <div><label style="font-size:0.8rem;font-weight:600;">Taux TVA (%)</label><input type="number" step="0.01" id="s-vat" value="${s.vat_rate||19.25}"></div>
              <div><label style="font-size:0.8rem;font-weight:600;">Seuil alerte péremption (j)</label><input type="number" id="s-warn" value="${s.expiry_warn_days||90}"></div>
            </div>
            <div style="margin-bottom:0.75rem;"><label style="font-size:0.8rem;font-weight:600;">Mentions en bas du ticket</label><input id="s-footer" value="${s.footer||''}"></div>
            <div style="margin-bottom:1rem; padding:0.75rem; background:#f8fafc; border-radius:8px;">
              <label style="display:flex; align-items:center; gap:0.5rem; font-size:0.86rem; font-weight:600; cursor:pointer;">
                <input type="checkbox" id="s-cashier-rec" style="width:auto;" ${s.allow_cashier_receive===1?'checked':''}>
                Autoriser exceptionnellement le caissier à réceptionner les livraisons (désactivé par défaut — antifraude)
              </label>
            </div>
            <div style="margin-bottom:1rem; padding:0.75rem; background:#f8fafc; border-radius:8px;">
              <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:0.5rem;">
                <span style="font-weight:700; font-size:0.88rem;">Plan de comptes SYSCOHADA (paramétrable)</span>
                <button type="button" class="btn btn-secondary btn-sm" onclick="resetSyscohadaDefaults()">Réinitialiser les comptes par défaut</button>
              </div>
              <div style="display:grid; grid-template-columns:1fr 1fr 1fr; gap:0.5rem; font-size:0.8rem;">
                ${Object.entries(s.syscohada_accounts || {}).map(([k, v]) => `
                  <div><label>${k}</label><input class="sysc-inp" data-key="${k}" value="${v}"></div>
                `).join('')}
              </div>
            </div>
            <button type="submit" class="btn btn-primary" style="width:100%;">Enregistrer les paramètres</button>
          </form>
        </div>`;
      window._SYSCOHADA_DEFAULTS = s.syscohada_defaults || {};
    }
    function resetSyscohadaDefaults() {
      const defs = window._SYSCOHADA_DEFAULTS || {};
      document.querySelectorAll('.sysc-inp').forEach(inp => {
        if (defs[inp.dataset.key]) inp.value = defs[inp.dataset.key];
      });
      showToast('Comptes SYSCOHADA réinitialisés (cliquez sur Enregistrer).', 'info');
    }
    async function saveSet(e) {
      e.preventDefault();
      const sysc = {};
      document.querySelectorAll('.sysc-inp').forEach(inp => { sysc[inp.dataset.key] = inp.value.trim(); });
      await api('/api/settings', 'POST', {
        name: document.getElementById('s-name').value,
        city: document.getElementById('s-city').value,
        address: document.getElementById('s-addr').value,
        phone: document.getElementById('s-phone').value,
        whatsapp: document.getElementById('s-wa').value,
        email: document.getElementById('s-email').value,
        owner_name: document.getElementById('s-owner').value,
        ordre_no: document.getElementById('s-ordre').value,
        opening_auth: document.getElementById('s-auth').value,
        tax_id: document.getElementById('s-niu').value,
        opening_hours: document.getElementById('s-hours').value,
        receipt_format: document.getElementById('s-fmt').value,
        vat_rate: parseFloat(document.getElementById('s-vat').value || 19.25),
        expiry_warn_days: parseInt(document.getElementById('s-warn').value || 90),
        footer: document.getElementById('s-footer').value,
        allow_cashier_receive: document.getElementById('s-cashier-rec').checked ? 1 : 0,
        syscohada_accounts: sysc
      });
      showToast('Paramètres enregistrés.', 'success'); initSession();
    }

    async function loadSubscriptionView() {
      const s = await api('/api/settings');
      const expFr = fmtDateFR(s.subscription_expires_at);
      document.getElementById('main-content').innerHTML = `
        <div class="card" style="max-width:650px;">
          <div class="card-title">Mon abonnement PharmaClair</div>
          <p style="margin-bottom:0.5rem;">Formule actuelle : <b>Professionnel — 35 000 FCFA / mois</b></p>
          <p style="margin-bottom:1.25rem;">Statut : <span class="badge badge-success">${trStatus(s.subscription_status)}</span> • Expire le : <b>${expFr}</b></p>
          <div style="display:flex; gap:0.5rem; flex-wrap:wrap;">
            <button class="btn btn-primary" onclick="paySasPay(1)">Renouveler 1 Mois (35 000 FCFA)</button>
            <button class="btn btn-secondary" onclick="paySasPay(3)">Renouveler 3 Mois (95 000 FCFA)</button>
          </div>
        </div>`;
    }
    async function paySasPay(m) {
      const res = await api('/api/subscription/pay', 'POST', { months: m, method: 'orange_money', phone: '+237699000000' });
      showToast(`Abonnement renouvelé ! Réf : ${res.payment_ref} • Montant : ${fmtFCFA(res.amount)}`, 'success');
      loadSubscriptionView();
    }

    window.addEventListener('DOMContentLoaded', () => { PharmaLocalDB.init(); initSession(); });
  </script>
</body>
</html>"""

def make_handler(c):
    class H(BaseHTTPRequestHandler):
        def _send(self, code, data, content_type="application/json; charset=utf-8", extra_headers=None):
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            if extra_headers:
                for hk, hv in extra_headers:
                    self.send_header(hk, hv)
            b = data if isinstance(data, (bytes, bytearray)) else (data.encode("utf-8") if isinstance(data, str) else json.dumps(data).encode("utf-8"))
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def _get_cookie_token(self):
            raw = self.headers.get("Cookie") or ""
            for part in raw.split(";"):
                kv = part.strip()
                if kv.startswith("pc_session="):
                    return kv[len("pc_session="):].strip()
            return ""

        def _get_auth_user(self):
            self._used_cookie_auth = False
            hdr = self.headers.get("Authorization") or ""
            if hdr.startswith("Bearer "):
                token = hdr[7:].strip()
            else:
                token = self._get_cookie_token()
                if token:
                    self._used_cookie_auth = True
            if not token and "?" in self.path:
                qs = parse_qs(urlparse(self.path).query)
                token = qs.get("token", [""])[0]
            self._auth_token = token
            return security.auth(c, token)

        def _run(self, method):
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)
            p = path.split("/")

            if method == "GET" and path in ("/", "/index.html", "/workspace", "/platform-admin"):
                demo_html = ""
                if DEMO_MODE:
                    demo_html = """<div style="margin-top:1.25rem; background:#f8fafc; padding:0.85rem; border-radius:8px;">
                      <div style="font-size:0.78rem; font-weight:700; color:var(--text-muted); margin-bottom:0.4rem;">Comptes de démonstration isolés :</div>
                      <span class="demo-pill" onclick="fillL('titulaire','admin123')">Titulaire (Officine)</span>
                      <span class="demo-pill" onclick="fillL('caissier1','caisse123')">Caissier</span>
                      <span class="demo-pill" onclick="fillL('magasinier','stock123')">Magasinier</span>
                    </div>"""
                return self._send(200, HTML_PAGE.replace("<!--DEMO_ACCOUNTS-->", demo_html), "text/html; charset=utf-8")
            if method == "GET" and path in ("/manifest.webmanifest", "/manifest.json"):
                return self._send(200, PWA_MANIFEST, "application/manifest+json; charset=utf-8")
            if method == "GET" and path == "/sw.js":
                return self._send(200, SERVICE_WORKER_JS, "application/javascript; charset=utf-8")
            if method == "GET" and path.startswith("/icons/"):
                return self._send(200, PWA_ICON_SVG, "image/svg+xml; charset=utf-8")
            if method == "GET" and path == "/api/ping":
                return self._send(200, {"status": "ok", "version": APP_VERSION, "commit": BUILD_COMMIT, "server_time": schema.now()})

            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n) or b"{}") if n > 0 else {}
            ip = self.headers.get("X-Forwarded-For") or self.client_address[0]

            try:
                if method == "POST" and path == "/login":
                    tok, csrf = security.login_session(c, body.get("username", ""), body.get("password", ""), ip)
                    is_https = (self.headers.get("X-Forwarded-Proto") or "").lower() == "https"
                    ck = f"pc_session={tok}; HttpOnly; SameSite=Strict; Path=/" + ("; Secure" if is_https else "")
                    return self._send(200, {"token": tok, "csrf_token": csrf}, extra_headers=[("Set-Cookie", ck)])

                if method == "POST" and path == "/logout":
                    tok = self._get_cookie_token() or (self.headers.get("Authorization") or "").replace("Bearer ", "").strip()
                    if tok:
                        security.logout_session(c, tok, ip)
                    return self._send(200, {"status": "ok"}, extra_headers=[("Set-Cookie", "pc_session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0")])

                u = self._get_auth_user()
                if method == "POST" and getattr(self, "_used_cookie_auth", False):
                    csrf_hdr = self.headers.get("X-CSRF-Token") or ""
                    if not csrf_hdr or csrf_hdr != (u.get("csrf_token") or ""):
                        raise security.Denied("Jeton CSRF invalide ou manquant")

                if method == "GET" and path == "/me":
                    return self._send(200, {
                        "id": u["id"], "username": u["username"], "full_name": u.get("full_name", ""),
                        "role": u["role"], "pharmacy_id": u["pharmacy_id"], "branch_id": u.get("branch_id"),
                        "permissions": sorted(list(security.get_user_perms(c, u)))
                    })

                # --- ROUTES ADMINISTRATION PLATEFORME (/api/platform/*) ---
                if method == "GET" and path == "/api/platform/dashboard":
                    return self._send(200, platform_saas.get_platform_dashboard(c, u))
                if method == "GET" and path == "/api/platform/plans":
                    return self._send(200, platform_saas.list_plans(c))
                if method == "POST" and path == "/api/platform/onboard":
                    return self._send(200, platform_saas.onboard_new_pharmacy(c, u, body))
                if method == "POST" and path == "/api/platform/extend":
                    return self._send(200, platform_saas.extend_pharmacy_subscription(c, u, int(body["pharmacy_id"]), int(body["days"])))
                if method == "GET" and path == "/api/platform/crm":
                    return self._send(200, platform_saas.list_crm_prospects(c, u))
                if method == "GET" and path == "/api/platform/support":
                    return self._send(200, platform_saas.list_support_tickets(c, u))
                if method == "POST" and path == "/api/platform/seed_demo":
                    security.need_platform(u, "platform_admin")
                    seed_enterprise.seed_demo_catalog(c)
                    ph_a = c.execute("SELECT id FROM pharmacies WHERE id=1").fetchone()
                    ph_id = ph_a["id"] if ph_a else 1
                    return self._send(200, {
                        "status": "ok",
                        "drugs": c.execute("SELECT COUNT(*) FROM drugs WHERE pharmacy_id=?", (ph_id,)).fetchone()[0],
                        "customers": c.execute("SELECT COUNT(*) FROM customers WHERE pharmacy_id=?", (ph_id,)).fetchone()[0],
                        "sales": c.execute("SELECT COUNT(*) FROM sales WHERE pharmacy_id=?", (ph_id,)).fetchone()[0],
                        "insurers": c.execute("SELECT COUNT(*) FROM insurers WHERE pharmacy_id=?", (ph_id,)).fetchone()[0]
                    })

                # --- ROUTES OPÉRATIONS OFFICINES ISOLÉES ---
                if method == "GET" and path == "/api/employee/workspace":
                    return self._send(200, pharmacy_ops.employee_workspace_summary(c, u))
                if method == "GET" and path == "/api/cash_register/me":
                    return self._send(200, pharmacy_ops.get_my_cash_register(c, u))
                if method == "POST" and path == "/api/cash_register/open":
                    return self._send(200, {"session_id": pharmacy_ops.open_cash_register(c, u, int(body.get("opening_balance", 0)))})
                if method == "POST" and path == "/api/cash_register/close":
                    return self._send(200, pharmacy_ops.close_cash_register(
                        c, u, body.get("counted_cash"), body.get("comments", ""),
                        billetage=body.get("billetage"),
                        declared_om=body.get("declared_om", 0),
                        declared_momo=body.get("declared_momo", 0),
                        declared_card=body.get("declared_card", 0),
                        declared_insurance=body.get("declared_insurance", 0)
                    ))
                if method == "GET" and path == "/api/lots/expiring":
                    return self._send(200, pharmacy_ops.list_expiring_lots(c, u, qs.get("days", ["90"])[0]))
                if method == "GET" and path == "/api/lots/search":
                    return self._send(200, pharmacy_ops.search_lots(c, u, qs.get("q", [""])[0], qs.get("location", [""])[0]))
                if method == "POST" and path == "/api/lots/block":
                    pharmacy_ops.block_lot(c, u, int(body["lot_id"]), body.get("status", "blocked"), body.get("reason", ""))
                    return self._send(200, {"status": "ok"})
                if method == "POST" and path == "/api/lots/location":
                    return self._send(200, pharmacy_ops.update_lot_location(c, u, int(body["lot_id"]), body.get("storage_location", "")))
                if method == "POST" and path == "/api/stock/adjustment_request":
                    return self._send(200, pharmacy_ops.submit_stock_adjustment_request(c, u, int(body["lot_id"]), int(body["qty_delta"]), body.get("reason_code", "erreur"), body.get("note", "")))
                if method == "GET" and path == "/api/purchase_orders/suggestions":
                    return self._send(200, pharmacy_ops.suggest_purchase_orders(c, u))
                if method == "GET" and path == "/api/purchase_orders":
                    return self._send(200, pharmacy_ops.list_purchase_orders(c, u))
                if method == "POST" and path == "/api/purchase_orders/create":
                    return self._send(200, pharmacy_ops.create_purchase_order_by_name(c, u, body.get("supplier_name", ""), body.get("items", []), body.get("notes", "")))
                if method == "GET" and path == "/api/quarantine/destruction":
                    return self._send(200, pharmacy_ops.list_destruction_pvs(c, u))
                if method == "POST" and path == "/api/quarantine/destruction":
                    return self._send(200, pharmacy_ops.create_destruction_pv(c, u, body.get("lot_ids", []), body.get("notes", "")))
                if method == "GET" and path == "/api/returns_supplier":
                    return self._send(200, pharmacy_ops.list_supplier_returns(c, u))
                if method == "POST" and path == "/api/returns_supplier/create":
                    return self._send(200, pharmacy_ops.create_supplier_return(c, u, body.get("supplier_name", ""), body.get("bl_number", ""), body.get("items", []), body.get("receipt_id")))
                if method == "POST" and path == "/api/returns_supplier/credit":
                    return self._send(200, pharmacy_ops.update_supplier_return_credit(c, u, int(body["return_id"]), body.get("status", "received"), body.get("credit_note_ref", "")))
                if method == "POST" and path == "/api/receive/delivery":
                    return self._send(200, pharmacy_ops.receive_supplier_delivery(c, u, body))
                if method == "GET" and path == "/api/receive/history":
                    return self._send(200, pharmacy_ops.list_goods_receipts(c, u))
                if method == "GET" and path == "/api/inventory/count_items":
                    return self._send(200, pharmacy_ops.list_physical_count_items(c, u, qs.get("category", [""])[0]))
                if method == "POST" and path == "/api/inventory/count_batch":
                    return self._send(200, pharmacy_ops.submit_inventory_count_batch(c, u, body.get("items", [])))
                if method == "POST" and path == "/api/inventory/count":
                    return self._send(200, pharmacy_ops.submit_inventory_count(c, u, int(body["lot_id"]), int(body["counted_qty"]), body.get("note", "")))
                if method == "GET" and path == "/api/approvals":
                    return self._send(200, pharmacy_ops.list_approval_requests(c, u))
                if method == "POST" and path == "/api/approvals/review":
                    return self._send(200, pharmacy_ops.review_approval_request(c, u, int(body["request_id"]), body["decision"], body.get("review_note", "")))
                if method == "GET" and path == "/api/tasks":
                    return self._send(200, pharmacy_ops.list_tasks(c, u))
                if method == "POST" and path == "/api/tasks/create":
                    return self._send(200, {"task_id": pharmacy_ops.create_employee_task(c, u, int(body["assigned_to"]), body["title"], body.get("instructions", ""), body.get("priority", "normal"))})
                if method == "POST" and path == "/api/tasks/complete":
                    return self._send(200, pharmacy_ops.complete_employee_task(c, u, int(body["task_id"]), body.get("completion_note", "")))
                if method == "GET" and path == "/api/customers":
                    return self._send(200, pharmacy_ops.list_customers_operational(c, u))
                if method == "POST" and path == "/api/customers/create":
                    return self._send(200, {"customer_id": pharmacy_ops.create_customer(c, u, body["name"], body["phone"], body.get("allergies", ""), body.get("insurance_info", ""))})
                if method == "POST" and path == "/api/customers/update":
                    return self._send(200, pharmacy_ops.update_customer(c, u, int(body["customer_id"]), body))
                if method == "GET" and len(p) == 4 and p[1] == "api" and p[2] == "customers" and p[3].isdigit():
                    return self._send(200, pharmacy_ops.get_customer_details(c, u, int(p[3])))
                if method == "GET" and path == "/api/prescriptions/pos":
                    return self._send(200, pharmacy_ops.list_prescriptions_for_pos(c, u))
                if method == "POST" and path == "/api/prescriptions/intake":
                    return self._send(200, pharmacy_ops.intake_prescription(
                        c, u, int(body["customer_id"]), body["doctor"],
                        drug_id=body.get("drug_id"), posology=body.get("posology", ""),
                        refills_total=int(body.get("refills_total", 1)),
                        expiry_date=body.get("expiry_date", "2027-12-31"),
                        items=body.get("items"), photo_data=body.get("photo_data", "")
                    ))
                if method == "POST" and path == "/api/prescriptions/validate":
                    return self._send(200, pharmacy_ops.validate_prescription(c, u, int(body["prescription_id"]), body.get("decision", "active")))
                if method == "GET" and path == "/api/roles/custom":
                    return self._send(200, pharmacy_ops.list_custom_roles(c, u))
                if method == "POST" and path == "/api/roles/custom/create":
                    return self._send(200, {"role_id": pharmacy_ops.create_custom_role(c, u, body["name"], body["permissions"])})
                if method == "GET" and path == "/owner/stats":
                    return self._send(200, pharmacy_ops.owner_dashboard_stats(c, u))
                if method == "GET" and path == "/api/finance/dashboard":
                    return self._send(200, pharmacy_ops.get_accountant_dashboard(c, u))
                if method == "GET" and path == "/api/cash_closings":
                    return self._send(200, pharmacy_ops.list_cash_closings_readonly(c, u))
                if method == "GET" and path == "/api/finance/pnl":
                    return self._send(200, pharmacy_ops.get_finance_pnl(
                        c, u, qs.get("period", ["all"])[0], qs.get("start", [None])[0], qs.get("end", [None])[0]
                    ))
                if method == "GET" and path == "/api/finance/export/syscohada":
                    return self._send(200, pharmacy_ops.export_syscohada_csv(c, u, qs.get("start", [None])[0], qs.get("end", [None])[0]), "text/csv; charset=utf-8")
                if method == "GET" and path == "/api/finance/export":
                    return self._send(200, pharmacy_ops.export_finance_table_csv(
                        c, u, qs.get("kind", ["pnl"])[0], qs.get("period", ["all"])[0],
                        qs.get("start", [None])[0], qs.get("end", [None])[0],
                        qs.get("method", [""])[0], qs.get("cashier", [""])[0]
                    ), "text/csv; charset=utf-8")
                if method == "POST" and path == "/api/expenses/create":
                    return self._send(200, {"expense_id": pharmacy_ops.record_expense(
                        c, u, int(body["amount"]), body.get("category", "autres"), body.get("description", ""),
                        body.get("frequency", "ponctuelle"), body.get("start_date"), body.get("end_date")
                    )})
                if method == "POST" and path == "/api/expenses/update":
                    return self._send(200, pharmacy_ops.update_expense(
                        c, u, int(body["expense_id"]), int(body["amount"]), body.get("category", "autres"),
                        body.get("description", ""), body.get("frequency", "ponctuelle"),
                        body.get("start_date"), body.get("end_date")
                    ))
                if method == "POST" and path == "/api/expenses/delete":
                    return self._send(200, pharmacy_ops.delete_expense(c, u, int(body["expense_id"])))
                if method == "GET" and path == "/api/expenses":
                    return self._send(200, pharmacy_ops.list_expenses(c, u))
                if method == "GET" and path == "/api/audit":
                    return self._send(200, pharmacy_ops.get_audit_logs_and_anomalies(
                        c, u, qs.get("date", [""])[0], qs.get("user", [""])[0], qs.get("action", [""])[0]
                    ))
                if method == "POST" and path == "/api/drugs/upsert":
                    return self._send(200, {"drug_id": pharmacy_ops.upsert_drug(c, u, body)})
                if method == "GET" and path == "/api/stock/export":
                    return self._send(200, pharmacy_ops.export_stock_valuation_csv(c, u), "text/csv; charset=utf-8")
                if method == "GET" and path == "/api/stock/import/template":
                    return self._send(
                        200,
                        pharmacy_ops.generate_import_template_xlsx(c, u),
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        extra_headers=[("Content-Disposition", 'attachment; filename="modele_import_stock.xlsx"')]
                    )
                if method == "POST" and path == "/api/stock/import/preview":
                    import base64 as _b64
                    raw_bytes = _b64.b64decode(body.get("content_b64", ""))
                    return self._send(200, pharmacy_ops.preview_stock_import(c, u, body.get("filename", "import.xlsx"), raw_bytes))
                if method == "POST" and path == "/api/stock/import/errors_xlsx":
                    return self._send(
                        200,
                        pharmacy_ops.generate_import_errors_xlsx(c, u, body.get("headers", []), body.get("error_rows", [])),
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        extra_headers=[("Content-Disposition", 'attachment; filename="erreurs_import_stock.xlsx"')]
                    )
                if method == "POST" and path == "/api/stock/import/confirm":
                    return self._send(200, pharmacy_ops.confirm_stock_import(c, u, body.get("filename", "import.xlsx"), body.get("rows", []), body.get("global_price_mode", "keep_old")))
                if method == "GET" and path == "/api/insurers":
                    return self._send(200, pharmacy_ops.list_insurers(c, u))
                if method == "POST" and path == "/api/insurers/create":
                    return self._send(200, {"insurer_id": pharmacy_ops.create_insurer(c, u, body["name"], int(body.get("default_coverage_pct", 80)), body.get("phone", ""), body.get("email", ""))})
                if method == "GET" and path == "/api/insurers/receivables":
                    return self._send(200, pharmacy_ops.list_insurance_receivables(c, u))
                if method == "POST" and path == "/api/insurers/mark_billed":
                    return self._send(200, pharmacy_ops.mark_insurance_billed(c, u, int(body["sale_id"])))
                if method == "POST" and path == "/api/insurers/mark_paid":
                    return self._send(200, pharmacy_ops.mark_insurance_paid(c, u, int(body["sale_id"]), body.get("paid_ref", ""), body.get("paid_date", "")))
                if method == "POST" and path == "/user/create":
                    pharmacy_ops.create_user(c, u, body["username"], body["password"], body["role"], full_name=body.get("full_name", ""), email=body.get("email", ""))
                    return self._send(200, {"status": "ok"})
                if method == "POST" and path == "/user/toggle_active":
                    pharmacy_ops.toggle_user_active(c, u, int(body["user_id"]), body["active"])
                    return self._send(200, {"status": "ok"})
                if method == "POST" and path == "/api/users/update":
                    return self._send(200, pharmacy_ops.update_user_details(c, u, int(body["user_id"]), body))
                if method == "GET" and path == "/api/branches":
                    return self._send(200, pharmacy_ops.list_branches(c, u))
                if method == "GET" and path == "/users":
                    return self._send(200, pharmacy_ops.list_users(c, u))
                if method == "GET" and path == "/drugs":
                    return self._send(200, pharmacy_ops.list_drugs_with_stock(c, u))
                if method == "GET" and len(p) >= 3 and p[1] == "stock":
                    return self._send(200, pharmacy_ops.stock(c, u, int(p[2])))
                if method == "POST" and path == "/receive":
                    return self._send(200, {"lot_id": pharmacy_ops.receive(c, u, int(body["drug_id"]), body["lot_no"], body["expiry"], int(body["qty"]), int(body.get("purchase_cost", 0)))})
                if method == "POST" and path == "/sale":
                    return self._send(200, {"sale_id": pharmacy_ops.sell(
                        c, u, body["idem"], body["items"], body["method"], body.get("paid"),
                        customer_id=body.get("customer_id"), prescription_id=body.get("prescription_id"),
                        discount=int(body.get("discount", 0)),
                        prescription_info=body.get("prescription_info"),
                        momo_operator=body.get("momo_operator", ""),
                        payment_ref=body.get("payment_ref", ""),
                        insurer_id=body.get("insurer_id"),
                        insurer_part=int(body.get("insurer_part", 0)),
                        patient_part=body.get("patient_part")
                    )})
                if method == "GET" and path == "/api/psychotropics":
                    return self._send(200, pharmacy_ops.list_psychotropic_register(c, u))
                if method == "GET" and path == "/api/psychotropics/export":
                    return self._send(200, pharmacy_ops.export_psychotropic_csv(c, u), "text/csv; charset=utf-8")
                if method == "GET" and len(p) >= 3 and p[1] == "receipt":
                    return self._send(200, pharmacy_ops.receipt(c, u, int(p[2]), reprint=True))
                if method == "GET" and path == "/sales":
                    return self._send(200, pharmacy_ops.sales_list(c, u, qs.get("limit", ["200"])[0], qs.get("offset", ["0"])[0]))
                if method == "GET" and path == "/prescriptions":
                    return self._send(200, pharmacy_ops.list_prescriptions(c, u))
                if method == "POST" and path == "/cash_closing":
                    return self._send(200, pharmacy_ops.perform_cash_closing(c, u, int(body.get("initial_cash", 0)), int(body["counted_cash"])))
                if method == "GET" and path == "/api/settings":
                    return self._send(200, pharmacy_ops.get_pharmacy_settings(c, u))
                if method == "POST" and path == "/api/settings":
                    return self._send(200, pharmacy_ops.update_pharmacy_settings(c, u, body))
                if method == "POST" and path == "/api/subscription/pay":
                    return self._send(200, pharmacy_ops.pay_subscription_saspay(c, u, int(body.get("months", 1)), body.get("method", "orange_money"), body.get("phone", "")))
                if method == "POST" and path == "/api/sync/push":
                    return self._send(200, pharmacy_ops.sync_push_events(c, u, body.get("device_uuid", ""), body.get("events", [])))
                if method == "GET" and path == "/api/sync/pull":
                    return self._send(200, pharmacy_ops.sync_pull_delta(c, u, qs.get("since", [None])[0], qs.get("device_uuid", [""])[0]))
                if method == "GET" and path == "/export":
                    return self._send(200, pharmacy_ops.export_sales_csv(c, u), "text/csv; charset=utf-8")

                return self._send(404, {"error": "Endpoint inconnu"})
            except security.Denied as e:
                self._send(403, {"error": str(e)})
            except security.Conflict as e:
                self._send(409, {"error": str(e)})
            except Exception as e:
                self._send(500, {"error": f"Erreur serveur: {str(e)}"})

        def do_GET(self): self._run("GET")
        def do_POST(self): self._run("POST")

    return H

if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(line_buffering=True)
    except Exception:
        pass
    default_db = "pharmaclair_demo.db" if DEMO_MODE else "pharmaclair.db"
    db_file = os.environ.get("DB", default_db)
    conn = schema.connect(db_file)
    if DEMO_MODE or not conn.execute("SELECT 1 FROM users LIMIT 1").fetchone():
        seed_enterprise.seed_enterprise_data(conn)

    primary_port = int(os.environ.get("PORT", 8000))
    handler = make_handler(conn)

    ports_to_try = [primary_port]
    for p in (8000, 8080):
        if p not in ports_to_try:
            ports_to_try.append(p)

    class PharmaClairHTTPServer(ThreadingHTTPServer):
        daemon_threads = True
        allow_reuse_address = True
        request_queue_size = 64

    active_servers = []
    for p in ports_to_try:
        try:
            srv = PharmaClairHTTPServer(("0.0.0.0", p), handler)
            print(f"🚀 PharmaClair Enterprise SaaS à l'écoute sur http://0.0.0.0:{p}", flush=True)
            active_servers.append(srv)
        except Exception as e:
            print(f"Port {p} non disponible: {e}", flush=True)

    if not active_servers:
        sys.exit(1)

    for srv in active_servers[1:]:
        threading.Thread(target=srv.serve_forever, daemon=True).start()

    try:
        active_servers[0].serve_forever()
    except KeyboardInterrupt:
        pass
