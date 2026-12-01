import fs from 'node:fs';
import path from 'node:path';
import zlib from 'node:zlib';
import { getHistoricalRates } from 'dukascopy-node';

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
  const args = parseArgs(process.argv.slice(2));
  const instrument = args.instrument;
  const timeframe = args.timeframe || 'm1';
  const priceType = timeframe === 'tick' ? 'both' : (args['price-type'] || 'bid');
  const tz = args.timezone || 'utc';
  const format = args.format || 'csv';
  const output = args.output;
  const batchSize = Number(args['batch-size'] || 10);
  const pauseMs = Number(args['pause-ms'] || 250);

  if (!instrument || !args.from || !args.to || !output) {
    emit({ type: 'error', message: 'Missing required args: --instrument, --from, --to, --output' });
    process.exit(1);
  }

  const fromDate = new Date(`${args.from}T00:00:00.000Z`);
  // End date inclusive of the selected day (next day 00:00 UTC), capped at current time
  const toInclusiveEnd = new Date(`${args.to}T00:00:00.000Z`);
  toInclusiveEnd.setUTCDate(toInclusiveEnd.getUTCDate() + 1);
  const now = new Date();
  const effectiveTo = toInclusiveEnd > now ? now : toInclusiveEnd;

  if (Number.isNaN(fromDate.getTime()) || Number.isNaN(effectiveTo.getTime()) || fromDate >= effectiveTo) {
    emit({ type: 'error', message: `Invalid date range: ${args.from} -> ${args.to}` });
    process.exit(1);
  }

  fs.mkdirSync(path.dirname(output), { recursive: true });
  const tempOutput = `${output}.part`;
  const fileStream = fs.createWriteStream(tempOutput);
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

  emit({
    type: 'start',
    instrument,
    timeframe,
    priceType,
    totalChunks: chunks.length,
    from: fromDate.toISOString(),
    to: effectiveTo.toISOString(),
    output,
  });

  try {
    if (format === 'csv' || format === 'csv.gz') {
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
        const rows = await getHistoricalRates(baseOpts);
        rowsAdded = rows.length;
        if (format === 'jsonl') {
          for (const [ts, askPrice, bidPrice, askVol, bidVol] of rows) {
            lines += JSON.stringify({
              timestamp: formatTs(ts, tz, true),
              ask_price: askPrice,
              bid_price: bidPrice,
              ask_volume: askVol,
              bid_volume: bidVol,
            }) + '\n';
          }
        } else {
          for (const [ts, askPrice, bidPrice, askVol, bidVol] of rows) {
            lines += `${formatTs(ts, tz, true)},${askPrice},${bidPrice},${askVol},${bidVol}\n`;
          }
        }
      } else if (priceType === 'both') {
        const bidRows = await getHistoricalRates({ ...baseOpts, priceType: 'bid' });
        const askRows = await getHistoricalRates({ ...baseOpts, priceType: 'ask' });
        const merged = mergeBidAskCandles(bidRows, askRows);
        rowsAdded = merged.length;
        if (format === 'jsonl') {
          for (const { ts, bid, ask } of merged) {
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
          }
        } else {
          for (const { ts, bid, ask } of merged) {
            const b = bid ? `${bid[1]},${bid[2]},${bid[3]},${bid[4]},${bid[5]}` : ',,,,';
            const a = ask ? `${ask[1]},${ask[2]},${ask[3]},${ask[4]},${ask[5]}` : ',,,,';
            lines += `${formatTs(ts, tz, false)},${b},${a}\n`;
          }
        }
      } else {
        const rows = await getHistoricalRates({ ...baseOpts, priceType });
        rowsAdded = rows.length;
        if (format === 'jsonl') {
          for (const [ts, o, h, l, c, v] of rows) {
            lines += JSON.stringify({
              timestamp: formatTs(ts, tz, false),
              open: o,
              high: h,
              low: l,
              close: c,
              volume: v,
            }) + '\n';
          }
        } else {
          for (const [ts, o, h, l, c, v] of rows) {
            lines += `${formatTs(ts, tz, false)},${o},${h},${l},${c},${v}\n`;
          }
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

    fs.renameSync(tempOutput, output);
    const finalBytes = fs.statSync(output).size;
    const elapsedSec = Number(((Date.now() - startedAt) / 1000).toFixed(1));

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
      if (fs.existsSync(tempOutput)) fs.unlinkSync(tempOutput);
    } catch {}
    emit({ type: 'error', message: err?.message || String(err) });
    process.exit(1);
  }
}

main();
