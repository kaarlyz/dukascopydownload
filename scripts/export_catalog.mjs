import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { instrumentMetaData } from 'dukascopy-node';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const OUT_PATH = path.resolve(__dirname, '../data/instruments.json');

const FIAT_PREFIXES = new Set([
  'AED', 'AUD', 'CAD', 'CHF', 'CNH', 'CZK', 'DKK', 'EUR', 'GBP',
  'HKD', 'HUF', 'ILS', 'JPY', 'MXN', 'NOK', 'NZD', 'PLN', 'RON',
  'RUB', 'SAR', 'SEK', 'SGD', 'THB', 'TRY', 'USD', 'ZAR',
]);

const ALIASES = {
  xauusd: 'gold emas xau',
  xagusd: 'silver perak xag',
  usatechidxusd: 'nas100 nasdaq nasdaq100 nq ustec',
  usa500idxusd: 'spx500 sp500 s&p500 us500 es',
  usa30idxusd: 'us30 dow dj30 wallstreet',
  deuidxeur: 'dax dax40 ger30 ger40',
  ger30idxeur: 'dax dax40 ger30 ger40',
  gbridxgbp: 'ftse ftse100 uk100',
  jpnidxjpy: 'nikkei nk225 jp225',
  lightcmdusd: 'wti usoil crude oil',
  brentcmdusd: 'brent ukoil crude oil',
  gascmdusd: 'natgas natural gas',
  btcusd: 'bitcoin btc',
  ethusd: 'ethereum eth',
};

function classifyInstrument(id, name) {
  const base = name.split('/')[0];
  if (base.endsWith('.CMD') || base === 'XAU' || base === 'XAG') {
    return 'Metals/Cmdty';
  }
  if (base.endsWith('.IDX')) {
    return 'Indices';
  }
  if (base.endsWith('.TR') || base.endsWith('.FN')) {
    return 'Bonds/Funds';
  }
  if (base.includes('.')) {
    return 'Stocks/ETFs';
  }
  if (FIAT_PREFIXES.has(base)) {
    return 'Forex';
  }
  return 'Crypto';
}

function normalizeStartDate(rawDate, fallbackDates) {
  // dukascopy-node sometimes uses 2000-01-01T00:00:00.000Z as a placeholder for newer assets
  if (rawDate && !rawDate.startsWith('2000-01-01T00:00:00')) {
    return rawDate;
  }
  const validFallbacks = fallbackDates.filter(
    (d) => d && !d.startsWith('2000-01-01T00:00:00')
  );
  if (validFallbacks.length === 0) return rawDate || null;
  return validFallbacks.sort()[0];
}

const catalog = Object.entries(instrumentMetaData).map(([id, meta]) => {
  const category = classifyInstrument(id, meta.name);
  const startTick = meta.startHourForTicks || null;
  const startHour = meta.startMonthForHourlyCandles || null;
  const startDay = meta.startYearForDailyCandles || null;
  const startMinute = normalizeStartDate(meta.startDayForMinuteCandles, [
    startHour,
    startTick,
  ]);

  return {
    id,
    name: meta.name,
    code: meta.code,
    description: meta.description || meta.name,
    category,
    aliases: ALIASES[id] || '',
    startDates: {
      tick: startTick,
      s1: startTick,
      m1: startMinute,
      m5: startMinute,
      m15: startMinute,
      m30: startMinute,
      h1: startHour,
      h4: startHour,
      d1: startDay,
      mn1: startDay,
    },
  };
});

catalog.sort((a, b) => a.id.localeCompare(b.id));

fs.mkdirSync(path.dirname(OUT_PATH), { recursive: true });
fs.writeFileSync(OUT_PATH, JSON.stringify({ generatedAt: new Date().toISOString(), count: catalog.length, instruments: catalog }, null, 2));
console.log(`Exported ${catalog.length} instruments to ${OUT_PATH}`);
