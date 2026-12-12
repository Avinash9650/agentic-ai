import React, { useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';
import './style.css';

const callIdFromUrl = () => new URLSearchParams(location.search).get('id') || '';

async function api(path, options) {
  const response = await fetch(path, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || 'Request failed.');
  return data;
}

function reportRows(call) {
  const tfn = call.report.tfn ?? {};
  const flairPattern = /(?<![\w-])F[ \t-]*8[ \t-]*([0-9]{1,4}[A-Z]?)(?![\w-])/i;
  const inferredFlair = [tfn.flight_number, tfn.airline, tfn.subject, tfn.voc]
    .map(value => flairPattern.exec(value ?? '')).find(Boolean);
  const storedFlight = tfn.flight_number?.replace(flairPattern, (_, number) => `F8 ${number.toUpperCase()}`);
  const flight = call.manual_flight_number || storedFlight ||
    (inferredFlair ? `F8 ${inferredFlair[1].toUpperCase()}` : '');
  const recordedAirline = !flairPattern.test(tfn.airline ?? '') && (tfn.airline?.match(/\p{L}/gu)?.length ?? 0) >= 2 ? tfn.airline : '';
  const airline = call.manual_airline || recordedAirline || (flairPattern.test(flight) ? 'Flair Airlines' : '');
  const generatedDate = Number.isFinite(call.report.generated_at)
    ? new Intl.DateTimeFormat('en-IN', { day: '2-digit', month: 'short', year: 'numeric',
      hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23', timeZone: 'Asia/Kolkata' })
      .format(call.report.generated_at * 1000)
    : '';
  return [
    ['Date (IST)', generatedDate],
    ['Agent Name', tfn.agent_name || call.agent],
    ['Calling No.', call.manual_calling_no || tfn.calling_no],
    ['Call To No.', call.manual_call_to_no || tfn.call_to_no],
    ['Subject', tfn.subject],
    ['Airline Discussed', airline],
    ['Flight Number', flight],
    ['TST – Ticket Value', tfn.ticket_value],
    ['VOC – Voice of Customer', tfn.voc],
    ['QA Name', call.qa_name],
    ['Booking Reference', tfn.booking_reference || call.booking],
    ['Outcome', call.report.outcome],
  ].map(([label, value]) => [label, value || 'Not captured']);
}

function reportSections(report) {
  return [
    ['Call summary', report.summary || 'Not captured'],
    ['Detailed synopsis', report.synopsis || 'Not captured'],
  ];
}

function salesFindings(report) {
  return (report.findings ?? []).filter(({ area }) =>
    !/coaching|improvement|^aoi$/i.test(area)
  );
}

function downloadReport(call, rows) {
  const lines = ['AuditIQ TFN Report', '', ...rows.map(([label, value]) => `${label}: ${value}`)];
  for (const [title, content] of reportSections(call.report)) lines.push('', title, content);
  lines.push('', 'Sales findings');
  const findings = salesFindings(call.report);
  for (const { area, note, evidence } of findings) {
    lines.push('', `${area}: ${note}`, `Evidence: ${evidence || 'Needs Review'}`);
  }
  if (!findings.length) lines.push('No findings were recorded.');
  const file = new Blob(['\uFEFF', lines.join('\r\n'), '\r\n'], { type: 'text/plain;charset=utf-8' });
  const url = URL.createObjectURL(file);
  const link = document.createElement('a');
  link.href = url;
  link.download = `AuditIQ-TFN-Report-${call.id}.txt`;
  document.body.append(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function phoneHeaders(fields) {
  return {
    'X-Auditiq-Calling-No': encodeURIComponent(fields.get('callingNo')),
    'X-Auditiq-Call-To-No': encodeURIComponent(fields.get('callToNo')),
  };
}

function PhoneInputs({ call }) {
  return <>
    <label>Calling No. <small>Optional</small>
      <input type="tel" name="callingNo" maxLength={40} defaultValue={call?.manual_calling_no || ''} />
    </label>
    <label>Call To No. <small>Optional</small>
      <input type="tel" name="callToNo" maxLength={40} defaultValue={call?.manual_call_to_no || ''} />
    </label>
  </>;
}

function Report({ call, onSaved }) {
  const [message, setMessage] = useState('');
  const [saving, setSaving] = useState(false);

  async function saveDetails(event) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    setSaving(true);
    try {
      const saved = await api('/api/calls/' + call.id, {
        method: 'PATCH',
        headers: {
          ...phoneHeaders(fields),
          'X-Auditiq-Airline': encodeURIComponent(fields.get('airline')),
          'X-Auditiq-Flight-Number': encodeURIComponent(fields.get('flightNumber')),
        },
      });
      onSaved(call.id, saved);
      setMessage('Report details saved.');
    } catch (error) {
      setMessage(error.message);
    } finally {
      setSaving(false);
    }
  }

  const rows = call.report ? reportRows(call) : [];
  const findings = call.report ? salesFindings(call.report) : [];
  return <section id="report" aria-live="polite">
    <h2>TFN report · {call.status}</h2>
    {call.error && <p className="error">{call.error}</p>}
    {call.report && <>
      <details>
        <summary>Edit report details</summary>
        <form onSubmit={saveDetails}>
          <PhoneInputs call={call} />
          <label>Airline Discussed
            <input name="airline" maxLength={160} defaultValue={call.manual_airline || ''} placeholder="Flair Airlines" />
          </label>
          <label>Flight Number
            <input name="flightNumber" maxLength={160} defaultValue={call.manual_flight_number || ''} placeholder="F8 655" />
          </label>
          <button disabled={saving}>Save report details</button>
          {message && <p role="status">{message}</p>}
        </form>
      </details>
      <button type="button" onClick={() => downloadReport(call, rows)}>Download TFN report (.txt)</button>
      <dl className="report-fields">{rows.map(([label, value]) =>
        <div key={label}><dt>{label}</dt><dd>{value}</dd></div>
      )}</dl>
      {reportSections(call.report).map(([title, content]) =>
        <div key={title}><h3>{title}</h3><p className="report-text">{content}</p></div>
      )}
      <h3>Sales findings</h3>
      {findings.length ? <ul>{findings.map(({ area, note, evidence }, index) =>
        <li key={index}><strong>{area}</strong> · {note}<p>Evidence · {evidence || 'Needs Review'}</p></li>
      )}</ul> : <p>No findings were recorded.</p>}
    </>}
  </section>;
}

const indiaTime = value => new Date(value * 1000).toLocaleString('en-IN', {
  timeZone: 'Asia/Kolkata', hour12: false
});

function App() {
  const [data, setData] = useState({ calls: [], agents: [] });
  const [range, setRange] = useState('');
  const [from, setFrom] = useState('');
  const [until, setUntil] = useState('');
  const [tfn, setTfn] = useState('');
  const [rangeMessage, setRangeMessage] = useState('');
  const [countResult, setCountResult] = useState(null);
  const [counting, setCounting] = useState(false);
  const [connecting, setConnecting] = useState(false);
  async function connectRingCentral(event) {
    event.preventDefault();
    setConnecting(true);
    try {
      const status = await api('/api/ringcentral/connect', { method: 'POST' });
      setData(current => ({ ...current, connection: status.connection }));
      setRangeMessage('');
    } catch (error) { setRangeMessage(error.message); }
    finally { setConnecting(false); }
  }
  const [checked, setChecked] = useState([]);
  const [deleteMessage, setDeleteMessage] = useState('');
  const [deleting, setDeleting] = useState(false);
  const visible = data.calls.filter(row => ['Queued','Cancelled','Failed','Report Ready'].includes(row.status));
  const chosen = visible.filter(row => checked.includes(row.id)).map(row => row.id);
  async function deleteSelected() {
    if (!chosen.length || !window.confirm(`Permanently delete ${chosen.length} selected dashboard call(s) and their local reports? Existing Google Sheet rows will stay.`)) return;
    setDeleting(true);
    try {
      const result = await api('/api/calls/delete',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({ids:chosen})});
      setChecked([]);
      setData(current=>({...current,calls:current.calls.filter(row=>!result.removed.includes(row.id))}));
      if (result.removed.includes(selected)) open('');
      setDeleteMessage(`Deleted: ${result.removed.length}. Skipped: ${result.skipped} (active, awaiting sync, or unavailable).` +
        (result.cleanupPending ? ' Some audio files are awaiting cleanup.' : ''));
    } catch(error) { setDeleteMessage(error.message); }
    finally { setDeleting(false); }
  }
  async function cancelRange() {
    if (!window.confirm('Stop importing this range? Previously queued calls can still be processed.')) return;
    try {
      const result = await api('/api/import-range/'+data.request.id+'/cancel',{method:'POST'});
      setRangeMessage(result.cancelled ? 'Range cancelled.' : 'This range already finished.');
    } catch(error) { setRangeMessage(error.message); }
  }
  async function applyRange(event) {
    event.preventDefault();
    const action = event.nativeEvent.submitter?.value;
    const replay = action === 'replay';
    const importing = replay || action === 'import';
    const countOnly = action === 'count';
    const params = new URLSearchParams();
    const number = tfn.trim();
    if (number) {
      const digits = number.replace(/[^0-9]/g, '');
      if (!/^\+?[0-9(). -]+$/.test(number) || !/^[0-9]{7,15}$/.test(digits)) {
        setRangeMessage('Enter the complete TFN, including area code.');
        return;
      }
      params.set('tfn', number);
    }
    if (from || until || importing || countOnly) {
      const lo = Date.parse(from + ':00+05:30') / 1000;
      const hi = Date.parse(until + ':00+05:30') / 1000 + 60;
      if (!from || !until || !(hi > lo)) {
        setRangeMessage('Select both dates with the end at or after the start.');
        return;
      }
      params.set('from', lo);
      params.set('until', hi);
    }
    if (replay && !window.confirm(
      number
        ? 'Re-import all recordings for this TFN? New Sheet rows will be created.'
        : 'Re-import all recordings for ALL TFNs in this time range? New Sheet rows will be created.'
    )) return;
    const query = params.size ? '?' + params : '';
    if (countOnly) {
      setCounting(true); setCountResult(null); setRangeMessage('Checking RingCentral call count…');
      try { const result = await api('/api/call-count' + query, {method:'POST'}); setCountResult({...result, range: from + ' – ' + until + ' IST', tfn: number || 'All TFNs'}); setRangeMessage('Count complete. No audit jobs created.'); }
      catch(error) { setRangeMessage(error.message); }
      finally { setCounting(false); }
      return;
    }
    setRange(query);
    setRangeMessage('');
    if (importing) {
      try {
        await api('/api/import-range' + query + (replay ? '&replay=1' : ''), {method: 'POST'});
        setRangeMessage(replay ? 'Re-import submitted. Fresh jobs will appear under Filtered calls.' : 'Range submitted to the RingCentral dashboard importer.');
      } catch (error) { setRangeMessage(error.message); }
    }
  }
  const [selected, setSelected] = useState(callIdFromUrl);
  const [call, setCall] = useState(null);
  const [loadError, setLoadError] = useState('');
  const [uploadError, setUploadError] = useState('');
  const [uploading, setUploading] = useState(false);

  useEffect(() => {
    const sync = () => setSelected(callIdFromUrl());
    window.addEventListener('popstate', sync);
    return () => window.removeEventListener('popstate', sync);
  }, []);

  useEffect(() => {
    let active = true;
    let timer;
    const controller = new AbortController();
    async function refresh() {
      const options = { signal: controller.signal };
      const results = await Promise.allSettled([
        api('/api/calls' + range, options),
        selected ? api('/api/calls/' + encodeURIComponent(selected), options) : null,
      ]);
      if (!active) return;
      const [overview, details] = results;
      if (overview.status === 'fulfilled') setData(overview.value);
      setCall(details.status === 'fulfilled' ? details.value : null);
      const error = results.find(result => result.status === 'rejected');
      setLoadError(error?.reason.message || '');
      timer = setTimeout(refresh, 3000);
    }
    refresh();
    return () => {
      active = false;
      controller.abort();
      clearTimeout(timer);
    };
  }, [selected, range]);

  function open(id) {
    history.pushState(null, '', id ? '/?id=' + id : '/');
    setSelected(id);
  }

  async function submit(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    const file = fields.get('recording');
    const kind = file.name.split('.').pop().toLowerCase();
    setUploading(true);
    setUploadError('');
    try {
      const queued = await api('/api/calls', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/octet-stream',
          ...phoneHeaders(fields),
          'X-Auditiq-QA-Name': encodeURIComponent(fields.get('qaName')),
          'X-Auditiq-Kind': kind,
        },
        body: file,
      });
      form.reset();
      open(queued.id);
    } catch (error) {
      setUploadError(error.message);
    } finally {
      setUploading(false);
    }
  }

  return <>
    <header><a className="brand" href="/">▥ AuditIQ<small>QUALITY INTELLIGENCE</small></a><nav><a href="#overview">Overview</a><a href="#ringcentral">RingCentral</a><a href="#upload">Upload a call</a><a href="#agents">Agent performance</a><a href="#calls">Call history</a>{call && <a href="#report">Selected report</a>}</nav></header>
    <main>
      <div id="overview" className="heading"><div><small>OPERATIONS / QUALITY ASSURANCE</small><h1>Quality audit dashboard</h1><p>Review conversations and monitor audit activity.</p></div><span className="status" data-status={data.connection}>RingCentral · {data.connection || 'Checking'}</span></div><div className="metrics">{[['Calls in view',data.calls.length],['Reports ready',data.calls.filter(r=>r.status==='Report Ready').length],['In progress',data.calls.filter(r=>['Queued','Analyzing','Transcribing'].includes(r.status)).length],['Failed calls',data.calls.filter(r=>r.status==='Failed').length]].map(([label,value])=><div key={label}><small>{label}</small><strong>{value}</strong></div>)}</div>
      {loadError && <p className="error" role="alert">{loadError}</p>}
      <section id="ringcentral"><h2>RingCentral import</h2>
        <p role="status">{data.connection || 'Loading connection status…'}</p>
        {data.connection && !['Connecting','Connected'].includes(data.connection) && <button type="button" disabled={connecting} onClick={connectRingCentral}>Reconnect</button>}
        <h2>Call date and time (IST)</h2>
        <form className="range-form" onSubmit={applyRange}>
          <label>From<input type="datetime-local" value={from} onChange={e=>setFrom(e.target.value)} /></label>
          <label>Through<input type="datetime-local" value={until} onChange={e=>setUntil(e.target.value)} /></label>
          <label>TFN / Call To No. (optional)<input type="tel" value={tfn} maxLength={40}
            onChange={e=>setTfn(e.target.value)} placeholder="e.g. +1 888 555 0100" /></label>
          <div><button type="submit">Filter dashboard</button>{' '}
          <button type="submit" value="count" disabled={counting || data.connection !== "Connected"}>{counting ? "Checking…" : "Check Call Count"}</button>{' '}
          <button type="submit" value="import" disabled={data.connection !== "Connected"}>Import this range</button>{' '}
          <button type="submit" value="replay" disabled={data.connection !== "Connected"}>Re-import to Sheet</button>{' '}
          <button type="button" onClick={()=>{setRange('');setFrom('');setUntil('');setTfn('');setRangeMessage('');setCountResult(null);}}>Clear filter</button></div>
        </form>
        <p className="hint">Import uses RingCentral call start time and includes the end minute. Normal import requires calls over 3 minutes. Re-import includes all available durations.</p>
        {data.request?.state === "Pending" && <button type="button" onClick={cancelRange}>Cancel last range</button>}
        {rangeMessage && <p role="status">{rangeMessage}</p>}
        {countResult && <div aria-live="polite"><h3>RingCentral count reconciliation</h3><p>{countResult.range} · {countResult.tfn}</p>
          <div className="metrics">{[['RingCentral calls',countResult.total],['Matched imported calls',countResult.imported],['Unmatched calls',countResult.missing],['Dashboard rows',countResult.dashboard_rows]].map(([label,value])=><div key={label}><small>{label}</small><strong>{value}</strong></div>)}</div>
          <div className="scroll"><table><thead><tr><th>Possible reason for unmatched calls</th><th>Count</th></tr></thead><tbody>{[['No usable recording',countResult.no_recording],['3 minutes or below (normal import excludes)',countResult.short],['Unknown duration',countResult.unknown_duration],['Other / not imported',countResult.not_imported]].map(([label,value])=><tr key={label}><td>{label}</td><td>{value}</td></tr>)}</tbody></table></div>
          <p className="hint">Matched by recording ID. Dashboard rows may include manual uploads or repeated imports. Count check does not download recordings or start audits.</p></div>}

        {data.request && <p>Last import: {indiaTime(data.request.lo)} – {indiaTime(data.request.hi-1)} IST{data.request.tfn && ' · TFN ' + data.request.tfn} · {data.request.state}{data.request.replay === 1 && ' · Fresh jobs queued: ' + data.request.fresh_jobs}</p>}
      </section>
      <div className="grid">
        <section id="upload"><h2>Upload a call</h2>
          {uploadError && <p className="error" role="alert">{uploadError}</p>}
          <form onSubmit={submit}>
            <label>QA Name<input name="qaName" required maxLength={120} /></label>
            <PhoneInputs />
            <label>Recording or transcript<input type="file" name="recording" required
              accept=".mp3,.wav,.m4a,.aac,.flac,.ogg,.opus,.webm,.mp4,.mpeg,.mpg,.txt,.srt,.vtt" /></label>
            <p className="hint">Audio up to 512 MB. TXT, SRT and VTT up to 2 MB.</p>
            <button disabled={uploading}>{uploading ? 'Uploading…' : 'Upload and analyze'}</button>
          </form>
        </section>
        <section id="agents"><h2>Salesperson overview</h2>
          <div className="scroll"><table>
            <thead><tr><th>Salesperson</th><th>Reviewed</th><th>On-call sales</th><th>Follow-ups</th></tr></thead>
            <tbody>{data.agents.map(agent => <tr key={agent.report_agent}>
              <td>{agent.report_agent}</td><td>{agent.reviewed}</td><td>{agent.sales || 0}</td><td>{agent.followups || 0}</td>
            </tr>)}
            {!data.agents.length && <tr><td colSpan={4}>Completed calls will appear here.</td></tr>}</tbody>
          </table></div>
        </section>
      </div>
      {call && call.id === selected && <Report key={call.id} call={call} onSaved={(id, saved) => {
        setCall(current => current?.id === id ? { ...current, ...saved } : current);
      }} />}
      <section id="calls"><h2>{range ? "Filtered calls" : "Recent calls"}</h2>
        <button type="button" disabled={!chosen.length || deleting} onClick={deleteSelected}>Delete selected ({chosen.length})</button>
        {deleteMessage && <p role="status">{deleteMessage}</p>}
        <div className="scroll"><table>
          <thead><tr><th><input type="checkbox" aria-label="Select all eligible visible calls" checked={visible.length > 0 && chosen.length === visible.length} onChange={e=>setChecked(e.target.checked ? visible.map(row=>row.id) : [])}/></th><th>Salesperson</th><th>Date and time (IST)</th><th>QA Name</th><th>Status</th></tr></thead>
          <tbody>{data.calls.map(row => <tr key={row.id}>
            <td><input type="checkbox" aria-label={'Select call '+row.id} disabled={!['Queued','Cancelled','Failed','Report Ready'].includes(row.status)}
              checked={checked.includes(row.id)} onChange={e=>setChecked(e.target.checked ? [...checked,row.id] : checked.filter(id=>id!==row.id))}/></td>
            <td><a href={'/?id=' + row.id} onClick={event => {
              if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
              event.preventDefault();
              open(row.id);
            }}>{row.agent || 'Open call'}</a></td><td>{indiaTime(row.call_start ?? row.created)} · {row.call_start == null ? 'Imported/uploaded' : 'Call start'}</td><td>{row.qa_name || '—'}</td><td><span className="status" data-status={row.status}>{row.status}</span></td>
          </tr>)}
          {!data.calls.length && <tr><td colSpan={5}>No calls in this view.</td></tr>}</tbody>
        </table></div>
      </section>
    </main>
  </>;
}

createRoot(document.getElementById('root')).render(<App />);
