import { AsyncLocalStorage } from 'node:async_hooks';
import dns from 'node:dns';
import fs from 'node:fs';
import net from 'node:net';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const DEFAULT_DOH_ENDPOINTS = [
  'https://1.1.1.1/dns-query',
  'https://1.0.0.1/dns-query',
  'https://cloudflare-dns.com/dns-query',
];

const dohContext = new AsyncLocalStorage();
const origLookup = dns.lookup.bind(dns);
const cache = new Map(); // `${host}:${qtype}` -> { expiresAt, ips }
const pinnedHosts = new Set();

let hookInstalled = false;
let globalDoh = false;
let dohCooldownUntil = 0;
const DOH_COOLDOWN_MS = 60_000;

function repoRoot() {
  return path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
}

export function loadLocalEnv(baseDir = repoRoot()) {
  const envPath = path.join(baseDir, '.env');
  if (!fs.existsSync(envPath)) return;
  let content = '';
  try {
    content = fs.readFileSync(envPath, 'utf8');
  } catch {
    return;
  }
  for (const raw of content.split(/\r?\n/)) {
    let line = raw.trim();
    if (!line || line.startsWith('#')) continue;
    if (line.startsWith('export ')) line = line.slice(7).trim();
    const eq = line.indexOf('=');
    if (eq === -1) continue;
    const key = line.slice(0, eq).trim();
    let val = line.slice(eq + 1).trim();
    if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(key)) continue;
    if (val.length >= 2 && val[0] === val[val.length - 1] && (val[0] === '"' || val[0] === "'")) {
      val = val.slice(1, -1);
    }
    if (!(key in process.env)) {
      process.env[key] = val;
    }
  }
}

export function getDohMode() {
  const raw = String(process.env.DUKA_DOH || 'on').trim().toLowerCase();
  if (raw === 'auto') return 'auto';
  if (['0', 'false', 'off', 'no'].includes(raw)) return 'off';
  return 'on';
}

export function hasActiveProxy() {
  return Boolean(
    process.env.DUKA_PROXY ||
      process.env.HTTPS_PROXY ||
      process.env.https_proxy ||
      process.env.HTTP_PROXY ||
      process.env.http_proxy ||
      process.env.ALL_PROXY ||
      process.env.all_proxy
  );
}

export function getDohEndpoints() {
  const out = [];
  const custom = String(process.env.DUKA_DOH_URL || '').trim();
  if (custom) {
    for (const part of custom.split(',')) {
      const url = part.trim();
      if (url.startsWith('https://') && !out.includes(url)) out.push(url);
    }
  }
  for (const url of DEFAULT_DOH_ENDPOINTS) {
    if (!out.includes(url)) out.push(url);
  }
  return out;
}

function getDohHostnames() {
  const hosts = new Set();
  for (const url of getDohEndpoints()) {
    try {
      hosts.add(new URL(url).hostname.toLowerCase().replace(/\.$/, ''));
    } catch {}
  }
  return hosts;
}

function isBypassHost(hostname) {
  const h = String(hostname || '').trim().toLowerCase().replace(/\.$/, '');
  if (!h || h === 'localhost' || h.endsWith('.local')) return true;
  if (net.isIP(h) !== 0) return true;
  if (getDohHostnames().has(h)) return true;
  return false;
}

export async function resolveDoh(hostname, qtype = 'A', timeoutMs = 3000) {
  const host = String(hostname || '').trim().toLowerCase().replace(/\.$/, '');
  if (!host || isBypassHost(host)) return [];
  const key = `${host}:${qtype}`;
  const now = Date.now();
  const cached = cache.get(key);
  if (cached && cached.expiresAt > now) return cached.ips.slice();
  if (dohCooldownUntil > now) return [];

  const expectedType = qtype === 'A' ? 1 : 28;
  const expectedFamily = qtype === 'A' ? 4 : 6;

  return dohContext.run(true, async () => {
    for (const endpoint of getDohEndpoints()) {
      const sep = endpoint.includes('?') ? '&' : '?';
      const url = `${endpoint}${sep}name=${encodeURIComponent(host)}&type=${qtype}`;
      try {
        const res = await fetch(url, {
          headers: {
            accept: 'application/dns-json',
            'user-agent': 'dukascopydownload/1.0',
          },
          signal: AbortSignal.timeout(timeoutMs),
        });
        if (!res.ok) continue;
        const payload = await res.json();
        if (payload?.Status !== 0 || !Array.isArray(payload?.Answer)) continue;
        const ips = [];
        let minTtl = 300;
        for (const ans of payload.Answer) {
          if (ans?.type !== expectedType) continue;
          const ip = String(ans?.data || '').trim();
          if (net.isIP(ip) !== expectedFamily) continue;
          if (!ips.includes(ip)) ips.push(ip);
          const ttl = Number(ans?.TTL);
          if (Number.isFinite(ttl) && ttl > 0) minTtl = Math.min(minTtl, ttl);
        }
        if (ips.length > 0) {
          const ttlClamped = Math.max(30, Math.min(600, minTtl));
          dohCooldownUntil = 0;
          cache.set(key, { expiresAt: Date.now() + ttlClamped * 1000, ips });
          return ips.slice();
        }
      } catch {
        continue;
      }
    }
    dohCooldownUntil = Date.now() + DOH_COOLDOWN_MS;
    return [];
  });
}

function patchedLookup(hostname, options, callback) {
  let opts = options;
  let cb = callback;
  if (typeof options === 'function') {
    cb = options;
    opts = {};
  } else if (typeof options === 'number') {
    opts = { family: options };
  } else if (!options) {
    opts = {};
  }

  const host = String(hostname || '').trim().toLowerCase().replace(/\.$/, '');
  const inDoh = Boolean(dohContext.getStore());
  const shouldUse = !inDoh && (globalDoh || pinnedHosts.has(host)) && !isBypassHost(host);
  if (!shouldUse) {
    return origLookup(hostname, options, callback);
  }

  const reqFamily = opts.family || 0;
  const wantAll = Boolean(opts.all);

  (async () => {
    const records = [];
    if (reqFamily === 0 || reqFamily === 4) {
      const ips4 = await resolveDoh(host, 'A');
      for (const ip of ips4) records.push({ address: ip, family: 4 });
    }
    if (reqFamily === 6 || (records.length === 0 && reqFamily === 0)) {
      const ips6 = await resolveDoh(host, 'AAAA');
      for (const ip of ips6) records.push({ address: ip, family: 6 });
    }
    if (records.length === 0) {
      return origLookup(hostname, options, callback);
    }
    if (wantAll) {
      cb(null, records);
    } else {
      cb(null, records[0].address, records[0].family);
    }
  })().catch(() => {
    origLookup(hostname, options, callback);
  });
}

export function installDohHook({ global = false } = {}) {
  if (global) globalDoh = true;
  if (!hookInstalled) {
    dns.lookup = patchedLookup;
    hookInstalled = true;
  }
}

export function isDnsOrTlsBlockError(err) {
  const cause = err?.cause;
  const code = cause?.code || err?.code || '';
  if (['ERR_TLS_CERT_ALTNAME_INVALID', 'ENOTFOUND', 'EAI_AGAIN'].includes(code)) {
    return true;
  }
  const msg = `${err?.message || ''} ${cause?.message || ''}`;
  return (
    msg.includes('ERR_TLS_CERT_ALTNAME_INVALID') ||
    msg.includes('Hostname/IP does not match certificate') ||
    msg.includes('TLS blocked')
  );
}

export function extractFailedHostname(err, fallbackHost = 'jetta.dukascopy.com') {
  const cause = err?.cause;
  if (cause?.host) return String(cause.host).trim().toLowerCase().replace(/\.$/, '');
  if (cause?.hostname) return String(cause.hostname).trim().toLowerCase().replace(/\.$/, '');
  const m = String(err?.message || '').match(/https?:\/\/([A-Za-z0-9.\-]+)/i);
  if (m) return m[1].toLowerCase().replace(/\.$/, '');
  return fallbackHost;
}

export async function enableDohForHost(hostname) {
  const host = String(hostname || '').trim().toLowerCase().replace(/\.$/, '');
  if (!host || isBypassHost(host)) return false;
  let ips = await resolveDoh(host, 'A');
  if (ips.length === 0) ips = await resolveDoh(host, 'AAAA');
  if (ips.length === 0) return false;
  pinnedHosts.add(host);
  installDohHook({ global: false });
  return true;
}

export function isHostPinned(hostname) {
  return pinnedHosts.has(String(hostname || '').trim().toLowerCase().replace(/\.$/, ''));
}

export function bootstrapNodeNetwork() {
  loadLocalEnv();
  if (getDohMode() === 'on' && !hasActiveProxy()) {
    installDohHook({ global: true });
  }
}
