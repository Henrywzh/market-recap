// Dispatches the refresh workflow's two editions a weekday: "close" at 16:20
// New York (Yahoo's closes have settled by 16:15; the recap is up about half an
// hour after the bell) and "evening" at 18:35. Before the open it dispatches the
// index gamma snapshot, at 07:40 and again at 08:40 (the second records only if
// the first failed or found OCC's file not yet updated), then at 09:00 rebuilds the
// POSITIONING panel so the page shows those levels. No routes, no fetch handler.

const refresh = (edition) => ({ workflow: 'refresh.yml', inputs: { deploy: 'true', edition } });
const gamma = { workflow: 'snapshots.yml', inputs: { kind: 'gamma' } };
const positioning = { workflow: 'refresh.yml', inputs: { deploy: 'true', mode: 'panels', panels: 'positioning' } };
const JOBS = { '07:40': gamma, '08:40': gamma, '09:00': positioning, '16:20': refresh('close'), '18:35': refresh('evening') };

// New York wall-clock time of an instant, "HH:MM".
export function newYorkClock(ms) {
  return new Intl.DateTimeFormat('en-GB', {
    timeZone: 'America/New_York', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
  }).format(new Date(ms));
}

// The job ({workflow, inputs}) a cron firing at `ms` stands for, or null for the
// other daylight-saving candidate.
export function jobAt(ms) {
  return JOBS[newYorkClock(ms)] ?? null;
}

export async function dispatch(env, job, fetcher = fetch) {
  const url = `https://api.github.com/repos/${env.REPO}/actions/workflows/${job.workflow}/dispatches`;
  const body = JSON.stringify({ ref: 'main', inputs: job.inputs });
  let last = null;
  for (let attempt = 0; attempt < 3; attempt += 1) {
    const response = await fetcher(url, {
      method: 'POST',
      headers: {
        Authorization: `Bearer ${env.GITHUB_TOKEN}`,
        Accept: 'application/vnd.github+json',
        'X-GitHub-Api-Version': '2022-11-28',
        'User-Agent': 'market-recap-dispatch',
        'Content-Type': 'application/json',
      },
      body,
    });
    if (response.status === 204) return { ok: true, status: 204 };
    last = { ok: false, status: response.status, text: (await response.text()).slice(0, 300) };
    if (response.status < 500) break;              // a refused token will not improve on retry
  }
  return last;
}

export default {
  async scheduled(event, env, ctx) {
    const job = jobAt(event.scheduledTime);
    if (!job) return;
    const name = `${job.workflow} · ${job.inputs.edition ?? job.inputs.kind ?? job.inputs.panels}`;
    if (!env.GITHUB_TOKEN) {
      console.error('GITHUB_TOKEN is not set: nothing dispatched');
      return;
    }
    ctx.waitUntil(dispatch(env, job).then((result) => {
      if (result.ok) console.log(`dispatched ${name}`);
      else console.error(`dispatch ${name} failed: HTTP ${result.status} ${result.text}`);
    }));
  },
};
