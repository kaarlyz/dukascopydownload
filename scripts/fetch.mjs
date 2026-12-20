import fs from 'node:fs';
import path from 'node:path';
import zlib from 'node:zlib';
import { getHistoricalRates } from 'dukascopy-node';
import {
  bootstrapNodeNetwork,
  enableDohForHost,
  extractFailedHostname,
  getDohMode,
  hasActiveProxy,
  isDnsOrTlsBlockError,
  isHostPinned,
} from './doh_hook.mjs';

function parseArgs(argv) {
  const args = {};
  for (let i = 0; i < argv.length; i++) {
    const key = argv[i];
    if (key.startsWith('--')) {
      const name = key.slice(2);
      const val = argv[i + 1] && !argv[i + 1].startsWith('--') ? argv[++i] : 'true';
      args[name] = val;
    }
  }
  return args;
}

function emit(obj) {
  process.stdout.write(JSON.stringify(obj) + '\n');
}

function formatErrorMessage(err) {
  const base = err?.message || String(err);
  const cause = err?.cause;
  if (!cause) return base;
  if (cause.code === 'ERR_TLS_CERT_ALTNAME_INVALID') {
    const host = cause.host || 'dukascopy.com';
    const alt = (cause.cert?.subjectaltname || '').replaceAll('DNS:', '').trim();
    const detail = alt || cause.reason || cause.code;
    const dohNote = isHostPinned(host) || getDohMode() === 'on' ? ' even via Cloudflare DoH' : '';
    return `TLS blocked for ${host}${dohNote} (${detail}) - Dukascopy may be ISP-blocked`;
  }
  const extra = [cause.code, cause.message].filter(Boolean).join(': ');
  return extra ? `${base} (${extra})` : base;
}

async function withDohRetry(fn) {
  try {
    return await fn();
  } catch (err) {
    if (getDohMode() === 'off' || hasActiveProxy() || !isDnsOrTlsBlockError(err)) {
      throw err;
    }
    const host = extractFailedHostname(err, 'jetta.dukascopy.com');
    if (!host || isHostPinned(host)) {
      throw err;
    }
    const ok = await enableDohForHost(host);
    if (!ok) {
      throw err;
    }
    emit({
      type: 'warning',
      message: `DNS/TLS mismatch for ${host}; retrying via Cloudflare DoH...`,
    });
    return await fn();
  }
}

const STEP_MS = {
  s1: 1000,
  m1: 60000,
  m5: 300000,
  m15: 900000,
  m30: 1800000,
  h1: 3600000,
  h4: 14400000,
  d1: 86400000,
};

function parseTsToMs(tsStr, tz) {
  const s = String(tsStr || '').trim();
  if (!s) return null;
  if (tz === 'unix') {
    const n = Number(s);
    return Number.isFinite(n) ? n : null;
  }
  const m = s.match(/^(\d{4})-(\d{2})-(\d{2}) (\d{2}):(\d{2}):(\d{2})(?:\.(\d{1,3}))?$/);
  if (!m) return null;
  const ms = Date.UTC(
    Number(m[1]),
    Number(m[2]) - 1,
    Number(m[3]),
    Number(m[4]),
    Number(m[5]),
    Number(m[6]),
    Number((m[7] || '0').padEnd(3, '0'))
  );
  return tz === 'wib' ? ms - 7 * 3600 * 1000 : ms;
}

function readLastTimestampMs(output, format, tz) {
  if (!fs.existsSync(output) || fs.statSync(output).size === 0) return null;
  let content = '';
  if (format === 'csv.gz') {
    content = zlib.gunzipSync(fs.readFileSync(output)).toString('utf8');
  } else {
    const fd = fs.openSync(output, 'r');
    try {
      const size = fs.fstatSync(fd).size;
      const readLen = Math.min(size, 16384);
      const buf = Buffer.alloc(readLen);
      fs.readSync(fd, buf, 0, readLen, size - readLen);
      content = buf.toString('utf8');
    } finally {
      fs.closeSync(fd);
    }
  }
  const lines = content.split(/\r?\n/).map((l) => l.trim()).filter(Boolean);
  if (lines.length === 0) return null;
  const lastLine = lines[lines.length - 1];
  if (format === 'jsonl') {
    try {
      return parseTsToMs(JSON.parse(lastLine).timestamp, tz);
    } catch {
      return null;
    }
  }
  if (lastLine.toLowerCase().startsWith('timestamp,')) return null;
  return parseTsToMs(lastLine.split(',')[0], tz);
}

function chunkDaysForTimeframe(tf) {
  switch (tf) {
    case 'tick':
    case 's1':
      return 7;
    case 'm1':
    case 'm5':
      return 30;
    case 'm15':
    case 'm30':
      return 90;
    case 'h1':
    case 'h4':
      return 365;
    default:
      return 1825;
  }
}

function formatTs(ms, tz, isTick) {
  if (tz === 'unix') return String(ms);
  const offsetMs = tz === 'wib' ? 7 * 3600 * 1000 : 0;
  const d = new Date(ms + offsetMs);
  const yyyy = d.getUTCFullYear();
  const mm = String(d.getUTCMonth() + 1).padStart(2, '0');
  const dd = String(d.getUTCDate()).padStart(2, '0');
  const hh = String(d.getUTCHours()).padStart(2, '0');
  const mi = String(d.getUTCMinutes()).padStart(2, '0');
  const ss = String(d.getUTCSeconds()).padStart(2, '0');
  if (isTick) {
    const mmm = String(d.getUTCMilliseconds()).padStart(3, '0');
    return `${yyyy}-${mm}-${dd} ${hh}:${mi}:${ss}.${mmm}`;
  }
  return `${yyyy}-${mm}-${dd} ${hh}:${mi}:${ss}`;
}

function buildChunks(startMs, endMs, chunkDays) {
  const stepMs = chunkDays * 24 * 3600 * 1000;
  const chunks = [];
  let cur = startMs;
  while (cur < endMs) {
    const next = Math.min(cur + stepMs, endMs);
    chunks.push([cur, next]);
    cur = next;
  }
  return chunks;
}

function getCsvHeader(timeframe, priceType) {
  if (timeframe === 'tick') {
    return 'timestamp,ask_price,bid_price,ask_volume,bid_volume\n';
  }
  if (priceType === 'both') {
    return 'timestamp,bid_open,bid_high,bid_low,bid_close,bid_volume,ask_open,ask_high,ask_low,ask_close,ask_volume\n';
  }
  return 'timestamp,open,high,low,close,volume\n';
}

function mergeBidAskCandles(bidRows, askRows) {
  const bidMap = new Map();
  for (const r of bidRows) bidMap.set(r[0], r);
  const askMap = new Map();
  for (const r of askRows) askMap.set(r[0], r);
  const allTs = Array.from(new Set([...bidMap.keys(), ...askMap.keys()])).sort((a, b) => a - b);
  return allTs.map((ts) => ({
    ts,
    bid: bidMap.get(ts) || null,
    ask: askMap.get(ts) || null,
  }));
}

function writeAsync(stream, chunk) {
  return new Promise((resolve, reject) => {
    if (stream.write(chunk)) {
      resolve();
    } else {
      stream.once('drain', resolve);
      stream.once('error', reject);
    }
  });
}

async function main() {
  bootstrapNodeNetwork();
  const args = parseArgs(process.argv.slice(2));
  const instrument = args.instrument;
  const timeframe = args.timeframe || 'm1';
  const priceType = timeframe === 'tick' ? 'both' : (args['price-type'] || 'bid');
  const tz = args.timezone || 'utc';
  const format = args.format || 'csv';
  const output = args.output;
  const appendRequested = args.append === 'true';
  const batchSize = Number(args['batch-size'] || 10);
  const pauseMs = Number(args['pause-ms'] || 250);

  if (!instrument || !args.from || !args.to || !output) {
    emit({ type: 'error', message: 'Missing required args: --instrument, --from, --to, --output' });
    process.exit(1);
  }
  if (!['csv', 'csv.gz', 'jsonl'].includes(format)) {
    emit({ type: 'error', message: `Unsupported format '${format}' for fetch.mjs (use csv, csv.gz, jsonl, or scripts/download.py for parquet)` });
    process.exit(1);
  }

  let skipUntilMs = null;
  let appending = false;
  if (appendRequested) {
    skipUntilMs = readLastTimestampMs(output, format, tz);
    appending = skipUntilMs !== null;
  }

  let fromDate = new Date(`${args.from}T00:00:00.000Z`);
  if (skipUntilMs !== null) {
    const resumeDay = new Date(skipUntilMs);
    resumeDay.setUTCHours(0, 0, 0, 0);
    if (resumeDay > fromDate) fromDate = resumeDay;
  }
  // End date inclusive of the selected day (next day 00:00 UTC), capped at current time
  const toInclusiveEnd = new Date(`${args.to}T00:00:00.000Z`);
  toInclusiveEnd.setUTCDate(toInclusiveEnd.getUTCDate() + 1);
  const now = new Date();
  const effectiveTo = toInclusiveEnd > now ? now : toInclusiveEnd;

  if (Number.isNaN(fromDate.getTime()) || Number.isNaN(effectiveTo.getTime()) || fromDate >= effectiveTo) {
    if (appending) {
      emit({ type: 'warning', message: 'Output file is already up to date.' });
      emit({ type: 'done', totalRows: 0, bytes: fs.statSync(output).size, elapsedSec: 0.1, output });
      return;
    }
    emit({ type: 'error', message: `Invalid date range: ${args.from} -> ${args.to}` });
    process.exit(1);
  }

  fs.mkdirSync(path.dirname(output), { recursive: true });
  const tempOutput = appending ? output : `${output}.part`;
  const fileStream = fs.createWriteStream(tempOutput, appending ? { flags: 'a' } : undefined);
  let outStream = fileStream;
  let gzipStream = null;
  if (format === 'csv.gz') {
    gzipStream = zlib.createGzip({ level: 6 });
    gzipStream.pipe(fileStream);
    outStream = gzipStream;
  }

  let cancelled = false;
  const onCancel = () => {
    cancelled = true;
  };
  process.on('SIGINT', onCancel);
  process.on('SIGTERM', onCancel);

  const chunks = buildChunks(fromDate.getTime(), effectiveTo.getTime(), chunkDaysForTimeframe(timeframe));
  const startedAt = Date.now();
  let totalRows = 0;
  const stepMs = STEP_MS[timeframe] || null;
  const quality = { rows: 0, firstTs: null, lastTs: null, duplicates: 0, outOfOrder: 0, gaps: 0, zeroVolume: 0 };
  const recordQuality = (ts, vol) => {
    if (quality.firstTs === null) quality.firstTs = ts;
    else if (quality.lastTs !== null) {
      const delta = ts - quality.lastTs;
      if (delta === 0) quality.duplicates++;
      else if (delta < 0) quality.outOfOrder++;
      else if (stepMs && delta > stepMs) quality.gaps++;
    }
    if (vol === 0) quality.zeroVolume++;
    quality.lastTs = ts;
    quality.rows++;
  };

  emit({
    type: 'start',
    instrument,
    timeframe,
    priceType,
    append: appending,
    totalChunks: chunks.length,
    from: fromDate.toISOString(),
    to: effectiveTo.toISOString(),
    output,
  });

  try {
    if (!appending && (format === 'csv' || format === 'csv.gz')) {
      await writeAsync(outStream, getCsvHeader(timeframe, priceType));
    }

    for (let idx = 0; idx < chunks.length; idx++) {
      if (cancelled) {
        throw new Error('Download cancelled by user');
      }
      const [cStart, cEnd] = chunks[idx];
      const baseOpts = {
        instrument,
        dates: { from: new Date(cStart), to: new Date(cEnd) },
        timeframe,
        format: 'array',
        volumes: true,
        ignoreFlats: true,
        batchSize,
        pauseBetweenBatchesMs: pauseMs,
        retryCount: 3,
        pauseBetweenRetriesMs: 1000,
        rateLimitRetryCount: 5,
      };

      let lines = '';
      let rowsAdded = 0;

      if (timeframe === 'tick') {
        const rows = await withDohRetry(() => getHistoricalRates(baseOpts));
        for (const [ts, askPrice, bidPrice, askVol, bidVol] of rows) {
          if (skipUntilMs !== null && ts <= skipUntilMs) continue;
          if (format === 'jsonl') {
            lines += JSON.stringify({
              timestamp: formatTs(ts, tz, true),
              ask_price: askPrice,
              bid_price: bidPrice,
              ask_volume: askVol,
              bid_volume: bidVol,
            }) + '\n';
          } else {
            lines += `${formatTs(ts, tz, true)},${askPrice},${bidPrice},${askVol},${bidVol}\n`;
          }
          recordQuality(ts, (askVol || 0) + (bidVol || 0));
          rowsAdded++;
        }
      } else if (priceType === 'both') {
        const bidRows = await withDohRetry(() => getHistoricalRates({ ...baseOpts, priceType: 'bid' }));
        const askRows = await withDohRetry(() => getHistoricalRates({ ...baseOpts, priceType: 'ask' }));
        const merged = mergeBidAskCandles(bidRows, askRows);
        for (const { ts, bid, ask } of merged) {
          if (skipUntilMs !== null && ts <= skipUntilMs) continue;
          if (format === 'jsonl') {
            lines += JSON.stringify({
              timestamp: formatTs(ts, tz, false),
              bid_open: bid ? bid[1] : null,
              bid_high: bid ? bid[2] : null,
              bid_low: bid ? bid[3] : null,
              bid_close: bid ? bid[4] : null,
              bid_volume: bid ? bid[5] : null,
              ask_open: ask ? ask[1] : null,
              ask_high: ask ? ask[2] : null,
              ask_low: ask ? ask[3] : null,
              ask_close: ask ? ask[4] : null,
              ask_volume: ask ? ask[5] : null,
            }) + '\n';
          } else {
            const b = bid ? `${bid[1]},${bid[2]},${bid[3]},${bid[4]},${bid[5]}` : ',,,,';
            const a = ask ? `${ask[1]},${ask[2]},${ask[3]},${ask[4]},${ask[5]}` : ',,,,';
            lines += `${formatTs(ts, tz, false)},${b},${a}\n`;
          }
          recordQuality(ts, (bid ? bid[5] : 0) + (ask ? ask[5] : 0));
          rowsAdded++;
        }
      } else {
        const rows = await withDohRetry(() => getHistoricalRates({ ...baseOpts, priceType }));
        for (const [ts, o, h, l, c, v] of rows) {
          if (skipUntilMs !== null && ts <= skipUntilMs) continue;
          if (format === 'jsonl') {
            lines += JSON.stringify({
              timestamp: formatTs(ts, tz, false),
              open: o,
              high: h,
              low: l,
              close: c,
              volume: v,
            }) + '\n';
          } else {
            lines += `${formatTs(ts, tz, false)},${o},${h},${l},${c},${v}\n`;
          }
          recordQuality(ts, v);
          rowsAdded++;
        }
      }

      if (lines.length > 0) {
        await writeAsync(outStream, lines);
      }
      totalRows += rowsAdded;
      const bytes = fs.existsSync(tempOutput) ? fs.statSync(tempOutput).size : 0;
      const elapsedSec = Math.max(0.1, (Date.now() - startedAt) / 1000);

      emit({
        type: 'progress',
        chunk: idx + 1,
        totalChunks: chunks.length,
        chunkFrom: new Date(cStart).toISOString().slice(0, 10),
        chunkTo: new Date(cEnd).toISOString().slice(0, 10),
        rowsAdded,
        totalRows,
        bytes,
        elapsedSec: Number(elapsedSec.toFixed(1)),
      });
    }

    await new Promise((resolve, reject) => {
      fileStream.on('finish', resolve);
      fileStream.on('error', reject);
      if (gzipStream) {
        gzipStream.end();
      } else {
        fileStream.end();
      }
    });

    if (!appending) {
      fs.renameSync(tempOutput, output);
    }
    const finalBytes = fs.statSync(output).size;
    const elapsedSec = Number(((Date.now() - startedAt) / 1000).toFixed(1));

    emit({
      type: 'quality',
      rows: quality.rows,
      firstTimestamp: quality.firstTs !== null ? formatTs(quality.firstTs, tz, timeframe === 'tick') : null,
      lastTimestamp: quality.lastTs !== null ? formatTs(quality.lastTs, tz, timeframe === 'tick') : null,
      duplicates: quality.duplicates,
      outOfOrder: quality.outOfOrder,
      gaps: quality.gaps,
      zeroVolume: quality.zeroVolume,
      expectedStepSec: stepMs ? stepMs / 1000 : null,
    });

    emit({
      type: 'done',
      totalRows,
      bytes: finalBytes,
      elapsedSec,
      output,
    });
  } catch (err) {
    try {
      outStream.destroy();
      fileStream.destroy();
      if (!appending && fs.existsSync(tempOutput)) fs.unlinkSync(tempOutput);
    } catch {}
    emit({ type: 'error', message: formatErrorMessage(err) });
    process.exit(1);
  }
}

main();
