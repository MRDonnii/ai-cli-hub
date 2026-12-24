// Reglerne, der gælder, uanset hvad agenten beder om. Ingen kald til browseren her, så de kan prøves alene.
let list = null;
export async function loadRules(read = async () => (await fetch(chrome.runtime.getURL('spaerret.json'))).json()) {
  list ||= await read();
  return list;
}

// En side er adresse, port og http/https tilsammen. To ting på samme maskine derhjemme er altså to sider.
export function siteOf(url) {
  try {
    const u = new URL(url);
    return u.protocol === 'https:' || u.protocol === 'http:' ? u.origin : '';
  } catch { return ''; }
}
export const hostOf = (site) => { try { return new URL(site).host; } catch { return ''; } };
// Browserens egne tilladelser kender ikke altid porten, så den udelades, og siteOf er den, der afgør det
export const patternOf = (site) => { const u = new URL(site); return `${u.protocol}//${u.hostname}/*`; };

// Hvorfor en side aldrig må bruges af en agent, eller tom
export function blockedWhy(url, hubs = []) {
  const site = siteOf(url);
  if (!site) return 'Siden er en del af browseren selv og kan ikke bruges af en agent';
  const host = new URL(site).hostname.toLowerCase().replace(/\.$/, '');
  if (hubs.some((h) => siteOf(h) && new URL(h).hostname === host && new URL(h).port === new URL(site).port)) return 'Det er selve hubben. Den må en agent ikke styre gennem browseren';
  if (!list) return 'Reglerne er ikke læst endnu';
  if (list.fri?.includes(host)) return ''; // åbne opslag på en side, der ellers er spærret
  if (list.sider.some((d) => host === d || host.endsWith(`.${d}`)) || host.split('.').some((label) => list.ord.some((w) => new RegExp(w).test(label)))) return `${host} er spærret for agenter`;
  return '';
}

export const IDLE_MS = 30 * 60 * 1000; // et ja slutter efter en halv time uden handlinger
export const QUIET_MS = 3000; // så længe skal brugeren have ladet siden være, før agenten fortsætter

// Adressen, som brugeren skrev den, gjort til en, der kan bruges. Uden http(s) prøves begge.
export function hubAddresses(text) {
  const t = text.trim().replace(/\/+$/, '');
  if (!t || /\s/.test(t)) return [];
  const tries = /^https?:\/\//i.test(t) ? [t] : /^(\d+\.){3}\d+|^\[|^[^./]+(:|$)|\.local(:|$)|:\d+$/.test(t) ? [`http://${t}`, `https://${t}`] : [`https://${t}`, `http://${t}`];
  return tries.flatMap((x) => { try { return [new URL(x).origin]; } catch { return []; } });
}

export function newer(a, b) {
  const n = (v) => String(v || '0').split('.').map(Number);
  const [x, y] = [n(a), n(b)];
  for (let i = 0; i < 3; i++) if ((x[i] || 0) !== (y[i] || 0)) return (x[i] || 0) > (y[i] || 0);
  return false;
}
