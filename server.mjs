import { homedir } from 'node:os';
import { spawn, execFile } from 'node:child_process';
import { createInterface } from 'node:readline';
import { createServer } from 'node:http';
import { randomUUID } from 'node:crypto';
import { createWriteStream, mkdirSync, readFileSync } from 'node:fs';
import { readFile, rename, rm } from 'node:fs/promises';
import { join } from 'node:path';
import { pipeline } from 'node:stream/promises';
import { DatabaseSync } from 'node:sqlite';

const root = import.meta.dirname;
const storage = join(root, 'storage');
const port = 8080;
const origin = `http://127.0.0.1:${port}`;
const transcripts = new Set(['txt', 'srt', 'vtt']);
const formats = new Set(['mp3', 'wav', 'm4a', 'aac', 'flac', 'ogg', 'opus', 'webm', 'mp4', 'mpeg', 'mpg', ...transcripts]);

mkdirSync(storage, { recursive: true, mode: 0o700 });
const db = new DatabaseSync(join(storage, 'audit.sqlite'), { timeout: 5000 });
db.exec(readFileSync(join(root, 'schema.sql'), 'utf8'));
const columns = new Set(db.prepare('PRAGMA table_info(calls)').all().map(column => column.name));
for (const name of ['qa_name', 'manual_calling_no', 'manual_call_to_no', 'manual_airline', 'manual_flight_number']) {
  if (!columns.has(name)) db.exec(`ALTER TABLE calls ADD COLUMN ${name} TEXT NOT NULL DEFAULT ''`);
}
if (!columns.has('call_start')) db.exec('ALTER TABLE calls ADD COLUMN call_start INTEGER');
db.exec("CREATE TABLE IF NOT EXISTS rc_ranges (id INTEGER PRIMARY KEY, lo INTEGER NOT NULL, hi INTEGER NOT NULL, state TEXT NOT NULL DEFAULT 'Pending')");
if (!db.prepare('PRAGMA table_info(rc_ranges)').all().some(column => column.name === 'tfn')) {
  db.exec("ALTER TABLE rc_ranges ADD COLUMN tfn TEXT NOT NULL DEFAULT ''");
}
if (!db.prepare('PRAGMA table_info(rc_ranges)').all().some(column => column.name === 'replay')) {
  db.exec("ALTER TABLE rc_ranges ADD COLUMN replay INTEGER NOT NULL DEFAULT 0");
}
db.exec("CREATE TABLE IF NOT EXISTS rc_range_jobs(range_id INTEGER, recording TEXT, job TEXT NOT NULL UNIQUE, PRIMARY KEY(range_id,recording))");
function phoneKey(value) {
  const digits = String(value ?? '').replace(/[^0-9]/g, '');
  return digits.length === 11 && digits.startsWith('1') ? digits.slice(1) : digits;
}
db.function('phone_key', { deterministic: true }, phoneKey);
const tfnCondition = `(? = '' OR phone_key(COALESCE(NULLIF(manual_call_to_no, ''), json_extract(report, '$.tfn.call_to_no'))) = ?)`;
const insert = db.prepare(`INSERT INTO calls(id, agent, booking, kind, created, qa_name,
  manual_calling_no, manual_call_to_no) VALUES(?,?,?,?,?,?,?,?)`);
const updateReport = db.prepare(`UPDATE calls SET manual_calling_no=?, manual_call_to_no=?,
  manual_airline=COALESCE(?, manual_airline), manual_flight_number=COALESCE(?, manual_flight_number)
  WHERE id=? AND status='Report Ready'`);
const detail = db.prepare('SELECT * FROM calls WHERE id=?');
const recent = db.prepare(`
  SELECT id, COALESCE(NULLIF(json_extract(report, '$.tfn.agent_name'), ''), agent) AS agent,
    booking, qa_name, created, call_start, status
  FROM calls WHERE COALESCE(call_start,created) >= ? AND COALESCE(call_start,created) < ? AND ${tfnCondition}
  ORDER BY COALESCE(call_start,created) DESC, id LIMIT ?
`);
const overview = db.prepare(`
  SELECT COALESCE(NULLIF(json_extract(report, '$.tfn.agent_name'), ''), NULLIF(agent, ''), 'Not captured') AS report_agent,
    COUNT(*) AS reviewed,
    SUM(json_extract(report, '$.outcome') = 'Confirmed on call') AS sales,
    SUM(json_extract(report, '$.outcome') = 'Follow-up pending') AS followups
  FROM calls WHERE status='Report Ready' AND COALESCE(call_start,created) >= ? AND COALESCE(call_start,created) < ? AND ${tfnCondition} GROUP BY report_agent ORDER BY reviewed DESC
`);

function json(response, status, data) {
  response.writeHead(status, { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' });
  response.end(JSON.stringify(data));
}

function readPhoneNumbers(req) {
  const numbers = ['x-auditiq-calling-no', 'x-auditiq-call-to-no'].map(header =>
    decodeURIComponent(req.headers[header] ?? '').trim()
  );
  if (numbers.some(number => number && (
    number.length > 40 || !/^\+?[0-9(). -]+$/.test(number) || !/[0-9]/.test(number)
  ))) throw new Error('Invalid phone number');
  return numbers;
}

async function upload(req, res) {
  if (req.headers.origin !== origin || req.headers['content-type'] !== 'application/octet-stream') {
    return json(res, 403, { error: 'Upload from the local dashboard.' });
  }
  let qaName;
  try {
    qaName = decodeURIComponent(req.headers['x-auditiq-qa-name'] ?? '').trim();
  } catch {
    return json(res, 400, { error: 'Invalid QA name.' });
  }
  let numbers;
  try {
    numbers = readPhoneNumbers(req);
  } catch {
    return json(res, 400, { error: 'Enter valid phone numbers or leave them blank.' });
  }
  const kind = req.headers['x-auditiq-kind'];
  const size = Number(req.headers['content-length']);
  const limit = (transcripts.has(kind) ? 2 : 512) * 1024 ** 2;
  if (!qaName || Buffer.byteLength(qaName) > 120) {
    return json(res, 400, { error: 'Enter a QA name of up to 120 bytes.' });
  }
  if (!formats.has(kind)) {
    return json(res, 400, { error: 'Unsupported file format. Select a supported audio file or transcript.' });
  }
  if (!Number.isSafeInteger(size) || size < 1 || size > limit) {
    return json(res, 413, { error: 'File must be non-empty and within the upload limit.' });
  }
  const id = randomUUID().replaceAll('-', '');
  const partial = join(storage, id + '.upload');
  const source = join(storage, id + '.source');
  try {
    await pipeline(req, createWriteStream(partial, { flags: 'wx', mode: 0o600 }));
    await rename(partial, source);
    insert.run(id, '', '', kind, Math.floor(Date.now() / 1000), qaName, ...numbers);
  } catch (err) {
    await Promise.allSettled([rm(partial, { force: true }), rm(source, { force: true })]);
    throw err;
  }
  return json(res, 201, { id });
}

let importer = null;
let connection = 'Disconnected';

function connectRingCentral() {
  if (importer) return;
  const file = join(process.env.LOCALAPPDATA || homedir(), 'AuditIQ', 'ringcentral.json');
  let values;
  try {
    values = JSON.parse(readFileSync(file, 'utf8').replace(/^\uFEFF/, ''));
  } catch {
    connection = 'Admin setup required: check the local ringcentral.json file.';
    return;
  }
  const keys = ['RC_CLIENT_ID', 'RC_CLIENT_SECRET', 'RC_JWT'];
  if (!keys.every(k => typeof values?.[k] === 'string' && values[k].trim() &&
      !values[k].includes('\0') && !values[k].startsWith('PASTE_'))) {
    connection = 'Admin setup required: complete the RingCentral settings.';
    return;
  }
  const python = process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python';
  const child = spawn(join(root,'.venv',python), ['-u',join(root,'ringcentral_import.py'),'dashboard'], {
    cwd: root, windowsHide: true, env: { ...process.env, AUDITIQ_MANAGED_RC:'1',
      ...Object.fromEntries(keys.map(key => [key, values[key].trim()])) }
  });
  importer = child;
  connection = 'Connecting';
  let failure = 'Importer stopped. Check the Python environment and reconnect.';
  createInterface({input:child.stdout}).on('line', line => {
    if (line === 'RC_READY' && child === importer) connection = 'Connected';
  });
  createInterface({input:child.stderr}).on('line', line => {
    const code = /HTTP Error (\d{3})/.exec(line);
    if (code) failure = 'RingCentral HTTP ' + code[1] + '. Check credentials and app permissions.';
  });
  child.on('error', () => { failure = 'Could not start the Python importer. Check the project .venv.'; });
  child.on('close', () => { if (importer === child) { importer = null; connection = failure; } });
}

async function deleteCalls(req, res) {
  if (req.headers.origin !== origin || req.headers['content-type'] !== 'application/json')
    return json(res,403,{error:'Use the local dashboard.'});
  let body = '';
  for await (const chunk of req) {
    if (Buffer.byteLength(body) + chunk.length > 1048576) return json(res,413,{error:'Select fewer calls.'});
    body += chunk;
  }
  let ids;
  try { ids = JSON.parse(body).ids; } catch { /* validated below */ }
  if (!Array.isArray(ids) || !ids.length || !ids.every(id=>typeof id === 'string' && /^[a-f0-9]{32}$/.test(id)))
    return json(res,400,{error:'Select valid calls.'});
  ids = [...new Set(ids)];
  const removed = [];
  db.exec('BEGIN IMMEDIATE');
  try {
    const outbox = db.prepare("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sheets_outbox'").get();
    const pending = outbox && db.prepare('SELECT 1 FROM sheets_outbox WHERE call_id=? AND synced=0');
    const clean = outbox && db.prepare('DELETE FROM sheets_outbox WHERE call_id=?');
    const remove = db.prepare("DELETE FROM calls WHERE id=? AND status IN ('Queued','Cancelled','Failed','Report Ready')");
    for (const id of ids) {
      if (pending && pending.get(id)) continue;
      if (remove.run(id).changes) {
        if (clean) clean.run(id);
        removed.push(id);
      }
    }
    db.exec('COMMIT');
  } catch (error) { db.exec('ROLLBACK'); throw error; }
  let cleanupPending = 0;
  for (const id of removed) {
    try { await rm(join(storage,id+'.source'),{force:true}); }
    catch { cleanupPending++; }
  }
  return json(res,200,{removed, skipped:ids.length-removed.length, cleanupPending});
}

const mime = { js: 'text/javascript', css: 'text/css', html: 'text/html' };
const server = createServer({ requestTimeout: 600_000 }, async (req, res) => {
  if (req.headers.host !== `127.0.0.1:${port}`) {
    return json(res, 403, { error: 'Open the dashboard using 127.0.0.1.' });
  }
  try {
    const path = new URL(req.url, origin).pathname;
    if (req.method === 'POST' && path === '/api/calls/delete') return await deleteCalls(req,res);
    const cancel = /^\/api\/import-range\/(\d+)\/cancel$/.exec(path);
    if (req.method === 'POST' && cancel) {
      if (req.headers.origin !== origin) return json(res,403,{error:'Use the local dashboard.'});
      const changed = db.prepare("UPDATE rc_ranges SET state='Cancelled' WHERE id=? AND state='Pending'").run(cancel[1]);
      return json(res,200,{cancelled:!!changed.changes});
    }
    if (req.method === 'POST' && path === '/api/ringcentral/connect') {
      if (req.headers.origin !== origin) return json(res,403,{error:'Use the local dashboard.'});
      connectRingCentral();
      return json(res,200,{connection});
    }
    if (req.method === 'POST' && path === '/api/calls') return await upload(req, res);
    const match = /^\/api\/calls\/([a-f0-9]{32})$/.exec(path);
    if (req.method === 'PATCH' && match) {
      if (req.headers.origin !== origin) return json(res, 403, { error: 'Edit from the local dashboard.' });
      let numbers;
      try {
        numbers = readPhoneNumbers(req);
      } catch {
        return json(res, 400, { error: 'Enter valid phone numbers or leave them blank.' });
      }
      let airline, flight;
      try {
        airline = req.headers['x-auditiq-airline'] === undefined ? null :
          decodeURIComponent(req.headers['x-auditiq-airline']).trim();
        flight = req.headers['x-auditiq-flight-number'] === undefined ? null :
          decodeURIComponent(req.headers['x-auditiq-flight-number']).trim().toUpperCase();
        if (airline && (airline.length > 160 || !/\p{L}/u.test(airline) || /[\r\n]/.test(airline))) throw new Error();
        if (flight && (flight.length > 160 || !flight.split(',').every(value =>
          /^(?:[A-Z]{2}|[A-Z][0-9]|[0-9][A-Z])[ -]?\d{1,4}[A-Z]?$/.test(value.trim())
        ))) throw new Error();
      } catch {
        return json(res, 400, { error: 'Enter an airline name and a flight number such as F8 655, or leave them blank.' });
      }
      if (!updateReport.run(...numbers, airline, flight, match[1]).changes) {
        return json(res, 404, { error: 'Completed report not found.' });
      }
      return json(res, 200, {
        manual_calling_no: numbers[0], manual_call_to_no: numbers[1],
        ...(airline !== null && { manual_airline: airline }),
        ...(flight !== null && { manual_flight_number: flight }),
      });
    }
    if ((req.method === 'GET' && path === '/api/calls') ||
        (req.method === 'POST' && ['/api/import-range', '/api/call-count'].includes(path))) {
      const params = new URL(req.url, origin).searchParams;
      const rawTfn = (params.get('tfn') || '').trim();
      const tfn = phoneKey(rawTfn);
      if (rawTfn && (!/^\+?[0-9(). -]+$/.test(rawTfn) || rawTfn.length > 40 || !/^[0-9]{7,15}$/.test(tfn)))
        return json(res, 400, { error: 'Enter the complete TFN, including area code.' });
      const lo = Number(params.get('from') || 0);
      const hi = Number(params.get('until') || 253402300800);
      if (!Number.isSafeInteger(lo) || !Number.isSafeInteger(hi) || lo < 0 || lo >= hi)
        return json(res, 400, { error: 'Select a valid time range.' });
      if (req.method === 'POST') {
        if (req.headers.origin !== origin) return json(res, 403, { error: 'Use the local dashboard.' });
        if (!params.get('from') || !params.get('until')) return json(res, 400, { error: 'Select both dates.' });
        if (path === '/api/call-count') {
          if (connection !== 'Connected') return json(res, 409, {error:'Connect RingCentral first.'});
          let values;
          try {
            values = JSON.parse(readFileSync(join(process.env.LOCALAPPDATA || homedir(), 'AuditIQ', 'ringcentral.json'), 'utf8').replace(/^\uFEFF/, ''));
          } catch { return json(res, 400, {error:'RingCentral configuration unavailable.'}); }
          const keys = ['RC_CLIENT_ID','RC_CLIENT_SECRET','RC_JWT'];
          if (!keys.every(key => typeof values[key] === 'string' && values[key].trim())) return json(res,400,{error:'RingCentral configuration incomplete.'});
          const python = process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python';
          const result = await new Promise((resolve,reject) => {
            execFile(join(root,'.venv',python), [join(root,'ringcentral_import.py'),'count','--start',String(lo),'--end',String(hi),'--tfn',tfn],
              {cwd:root,windowsHide:true,timeout:120000,env:{...process.env,...Object.fromEntries(keys.map(key=>[key,values[key].trim()]))}},
              (error,stdout) => { if(error) reject(error); else { try { resolve(JSON.parse(stdout)); } catch(e) { reject(e); } } });
          }).catch(()=>null);
          return result ? json(res,200,result) : json(res,502,{error:'Call count failed. Check RingCentral API access or try a shorter range.'});
        }
        const replay = params.get('replay') === '1' ? 1 : 0;
        if (replay && db.prepare("SELECT id FROM rc_ranges WHERE lo=? AND hi=? AND tfn=? AND replay=1 AND state='Pending'").get(lo,hi,tfn))
          return json(res, 409, { error: 'This re-import is already pending.' });
        db.prepare('INSERT INTO rc_ranges(lo,hi,tfn,replay) VALUES(?,?,?,?)').run(lo,hi,tfn,replay);
        return json(res, 202, { ok: true });
      }
      const filtered = !!tfn || params.has('from') || params.has('until');
      return json(res, 200, { calls: recent.all(lo, hi, tfn, tfn, filtered ? -1 : 100), agents: overview.all(lo, hi, tfn, tfn),
        connection, request: db.prepare('SELECT *, (SELECT COUNT(*) FROM rc_range_jobs j WHERE j.range_id=rc_ranges.id) AS fresh_jobs FROM rc_ranges ORDER BY id DESC LIMIT 1').get() });
    }
    if (req.method !== 'GET') return json(res, 405, { error: 'Method unavailable.' });
    

    if (match) {
      const row = detail.get(match[1]);
      if (!row) return json(res, 404, { error: 'Call not found.' });
      return json(res, 200, { ...row, report: row.report ? JSON.parse(row.report) : null });
    }
    const name = path === '/' ? 'index.html' : /^\/assets\/[\w-]+\.(?:js|css)$/.test(path) ? path.slice(1) : '';
    if (!name) return json(res, 404, { error: 'Page not found.' });
    let content;
    try {
      content = await readFile(join(root, 'dist', name));
    } catch (err) {
      if (err.code !== 'ENOENT') throw err;
      return json(res, 404, { error: 'App files missing. Run npm run build and reload.' });
    }
    res.writeHead(200, {
      'Content-Type': mime[name.split('.').at(-1)] + '; charset=utf-8',
      'X-Content-Type-Options': 'nosniff',
      'Content-Security-Policy': "default-src 'self'; frame-ancestors 'none'; base-uri 'none'",
    });
    res.end(content);
  } catch (err) {
    console.error('Request failed:', err.code ?? err.name);
    if (!res.destroyed) json(res, 500, { error: 'Request failed. Check the server window and try again.' });
  }
});
server.listen(port, '127.0.0.1', () => { console.log(`AuditIQ dashboard running at ${origin}`); connectRingCentral(); });
