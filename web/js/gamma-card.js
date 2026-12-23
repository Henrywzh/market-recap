// POSITIONING -> INDEX GAMMA: the levels the morning gamma snapshot recorded
// (panels/gamma.py). A model on OCC open interest, not dealer positions.

import { el, card, num, table, tag, periodSwitch, DASH } from './fmt.js';
import { render, multiLine } from './charts.js';

const present = (v) => v !== null && v !== undefined && Number.isFinite(v);
const BUCKET_LABEL = { '0DTE': '0DTE', '1DTE': '1DTE', '2-7DTE': '2–7DTE', '8-30DTE': '8–30DTE', '31-90DTE': '31–90DTE', '>90DTE': '>90DTE', all: 'ALL EXPIRIES' };
const PROFILE_BUCKETS = ['0DTE', 'all'];

export const level = (v) => (present(v) ? num(v, 0) : DASH);
export const gex = (v) => (present(v) ? `${v > 0 ? '+' : ''}${num(v, 2)}` : DASH);

// One table row's cells for a bucket; a skew-blind bucket says so.
export function bucketCells(b) {
  return [BUCKET_LABEL[b.name] || b.name, level(b.flip), level(b.call_wall), level(b.put_wall), gex(b.net_gex_bn),
    present(b.call_oi) && present(b.put_oi) ? num(b.call_oi + b.put_oi, 0) : DASH];
}

// Where spot sits against the flip, in words a reader can check against the table.
export function regimeText(spot, b) {
  if (!b || !present(spot)) return null;
  if (!present(b.flip)) return 'no negative-to-positive crossing within 70–130% of the close';
  const gap = (spot / b.flip - 1) * 100;
  return `close ${num(spot, 0)} is ${num(Math.abs(gap), 2)}% ${gap >= 0 ? 'above' : 'below'} the flip ${num(b.flip, 0)}`;
}

// The prior close with its date and where it was read; records before 2026-12-23 name no source.
export function closeText(idx, session) {
  return `Prior close ${level(idx.spot)} (${[session, idx.spot_source].filter(Boolean).join(', ')})`;
}

// Label alignment for the close and flip lines, given their positions among
// `count` strikes. Near each other, each label runs outward from its own line
// (the lower strike's to the left); apart, both stay centred, so one at the
// edge of the chart is not pushed off it.
export function labelAligns(close, flip, count) {
  if (Math.abs(close - flip) >= count * 0.3) return ['center', 'center'];
  return close < flip ? ['right', 'left'] : ['left', 'right'];
}

function strikeChart(node, bucket, spot) {
  const rows = bucket?.by_strike || [];
  if (!rows.length) { node.hidden = true; return; }
  node.hidden = false;
  const strikes = rows.map(([k]) => k);
  const nearest = (x) => strikes.reduce((best, k) => (Math.abs(k - x) < Math.abs(best - x) ? k : best), strikes[0]);
  render(node, (option, p) => {
    const at = (x) => strikes.indexOf(nearest(x));
    const [closeAlign, flipAlign] = present(bucket.flip) ? labelAligns(at(spot), at(bucket.flip), strikes.length) : ['center', 'center'];
    const marks = [{ xAxis: String(nearest(spot)), label: { formatter: `close ${num(spot, 0)}`, color: p.dim, fontSize: 10, align: closeAlign, padding: [0, 3] } }];
    if (present(bucket.flip)) marks.push({ xAxis: String(nearest(bucket.flip)), label: { formatter: `flip ${num(bucket.flip, 0)}`, color: p.accent, fontSize: 10, align: flipAlign, padding: [0, 3] }, lineStyle: { color: p.accent } });
    return {
      ...option,
      tooltip: { ...option.tooltip, valueFormatter: (v) => `${gex(v)} $bn` },
      xAxis: { ...option.xAxis, data: strikes.map(String), boundaryGap: true },
      series: [{
        type: 'bar', name: 'net gamma',
        data: rows.map(([, v]) => ({ value: v, itemStyle: { color: v >= 0 ? p.up : p.down } })),
        barMaxWidth: 8,
        markLine: { silent: true, symbol: 'none', lineStyle: { color: p.dim, type: 'dashed' }, data: marks },
      }],
    };
  });
}

function historyChart(node, rows) {
  const usable = (rows || []).filter((r) => present(r.spot));
  if (usable.length < 2) { node.hidden = true; return; }
  node.hidden = false;
  multiLine(node, usable.map((r) => r.date), {
    'Prior close': usable.map((r) => r.spot),
    Flip: usable.map((r) => (present(r.flip) ? r.flip : null)),
    'Call wall': usable.map((r) => r.call_wall ?? null),
    'Put wall': usable.map((r) => r.put_wall ?? null),
  }, { symbols: usable.length < 30 });
}

function indexCard(data, key) {
  const idx = data.indices[key];
  const byName = Object.fromEntries(idx.buckets.map((b) => [b.name, b]));
  let pick = '0DTE';
  const strikes = el('div', { class: 'chart', 'aria-label': `${idx.label} net gamma by strike` });
  const history = el('div', { class: 'chart', 'aria-label': `${idx.label} gamma levels by session` });
  const historyTitle = el('div', { class: 'dim field-note', text: 'LEVELS BY SESSION: prior close, flip and walls of the selected bucket' });
  const regime = el('div', { class: 'field-note' });
  const draw = () => {
    strikeChart(strikes, byName[pick], idx.spot);
    historyChart(history, idx.history?.[pick]);
    historyTitle.hidden = history.hidden;
    const words = regimeText(idx.spot, byName[pick]);
    regime.textContent = words ? `${BUCKET_LABEL[pick]}: ${words}${byName[pick]?.reliable ? '' : ' (skew-blind)'}` : '';
  };
  requestAnimationFrame(draw);
  const rows = idx.buckets.map((b) => el('tr', { class: b.reliable ? '' : 'dim' },
    bucketCells(b).map((text, i) => el('td', { class: i ? 'num' : '' }, i === 0 && !b.reliable ? [text, ' ', tag('SKEW-BLIND', 'warn', 'No skew in the volatility proxy: beyond a week the sign of net GEX is not reliable')] : [text]))));
  return card(`${idx.label.toUpperCase()} · FOR THE ${data.evaluation_session} OPEN`,
    periodSwitch(PROFILE_BUCKETS.map((b) => BUCKET_LABEL[b]), BUCKET_LABEL[pick], (label) => {
      pick = PROFILE_BUCKETS.find((b) => BUCKET_LABEL[b] === label) || '0DTE'; draw();
    }), [
      el('div', { class: 'stat-note', text: `${closeText(idx, data.prior_session)} · ${num(idx.open_interest, 0)} contracts open across ${num(idx.series_with_oi, 0)} series` }),
      table(['DTE', 'FLIP', 'CALL WALL', 'PUT WALL', 'NET GEX $BN', 'OPEN INT.'], rows),
      regime,
      el('div', { class: 'dim field-note', text: 'NET GAMMA BY STRIKE ($bn per 1%), within 6% of the close' }),
      strikes,
      historyTitle,
      history,
    ]);
}

export function gammaSection(data) {
  if (!data || data.unavailable || !Object.keys(data.indices || {}).length) {
    return el('div', { class: 'gap', text: `Index gamma levels were not built for this session${data?.unavailable ? `: ${data.unavailable}` : '.'}` });
  }
  const notes = [];
  if (data.oi_same_as_previous?.length) notes.push(`${data.oi_same_as_previous.join(', ')}: OCC's file was identical to the previous session's, so the open interest may be a session old.`);
  Object.entries(data.failed || {}).forEach(([k, why]) => notes.push(`${k} not computed: ${why}`));
  const v = data.vol_closes || {};
  return el('div', {}, [
    el('div', { class: 'grid two' }, Object.keys(data.indices).map((key) => indexCard(data, key))),
    ...notes.map((text) => el('div', { class: 'field-note warn', text })),
    el('details', { class: 'sx-fold' }, [el('summary', { text: 'Method, inputs & limits' }),
      el('div', { class: 'note-text', text: data.method }),
      el('div', { class: 'note-text', text: `Inputs (${data.prior_session} closes): VIX1D ${num(v.VIX1D, 2)} · VIX9D ${num(v.VIX9D, 2)} · VIX ${num(v.VIX, 2)} · VIX3M ${num(v.VIX3M, 2)} · VXN ${num(v.VXN, 2)} · rate ${present(data.rate?.continuous) ? `${num(data.rate.continuous * 100, 2)}%` : DASH} (${data.rate?.source || DASH}). Recorded ${data.fetched_at || DASH}; ${data.sessions_recorded} session(s) so far.` }),
      el('div', { class: 'note-text' }, [el('a', { href: data.source_url, target: '_blank', rel: 'noopener', text: 'OCC series search (open interest)' }), ` · ${data.permission_reference || ''}`]),
    ]),
  ]);
}
