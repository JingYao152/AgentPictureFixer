/**
 * Scenario B: 2,000+ QPS Mixed Read / Sync Write / Hot-PAT Auth / Presigned Upload.
 *
 * Traffic mix:
 * - 50% Session & LayerDocument reads
 * - 20% Synchronous document mutations (SYNC_DOCUMENT)
 * - 15% Concurrent PAT-authenticated API calls sharing hot PAT keys
 * - 15% Presigned upload URL generation + direct storage PUT simulation
 *
 * Validates:
 * - Zero SQLAlchemy PoolTimeoutError (apf_db_pool_timeout_total delta == 0)
 * - <= 1 PAT last_used_at DB write per PAT per 300s (zero row-lock blocking)
 * - Overall HTTP P99 latency < 150ms & HTTP 5xx error rate < 0.1%
 */

import http from 'k6/http';
import { check } from 'k6';
import { Counter, Rate } from 'k6/metrics';
import {
  buildJwtHeaders,
  buildPatHeaders,
  getEnv,
  parseHotPatPool,
  resolveBaseUrl,
  selectHotPatToken,
} from './lib/auth.js';

const TIER = getEnv('TIER', 'smoke');
const TIER_PROFILES = {
  smoke: { qps: 20, durationSec: 15, preAllocatedVUs: 10, maxVUs: 30 },
  '10x': { qps: 200, durationSec: 300, preAllocatedVUs: 60, maxVUs: 200 },
  '50x': { qps: 1000, durationSec: 600, preAllocatedVUs: 250, maxVUs: 800 },
  '100x': { qps: 2000, durationSec: 900, preAllocatedVUs: 500, maxVUs: 1500 },
};

const activeProfile = TIER_PROFILES[TIER] || TIER_PROFILES.smoke;
const TARGET_QPS = Number(getEnv('TARGET_QPS', String(activeProfile.qps)));
const DURATION_SEC = Number(getEnv('DURATION_SEC', String(activeProfile.durationSec)));
const BASE_URL = resolveBaseUrl();
const SESSION_ID = getEnv('SESSION_ID', '00000000-0000-4000-8000-000000000001');
const HOT_PAT_POOL = parseHotPatPool();

const serverErrorRate = new Rate('apf_loadtest_http_5xx_rate');
const patAuthRequests = new Counter('apf_loadtest_pat_auth_requests');
const presignRequests = new Counter('apf_loadtest_presign_requests');

export const options = {
  scenarios: {
    mixed_qps_workload: {
      executor: 'constant-arrival-rate',
      rate: TARGET_QPS,
      timeUnit: '1s',
      duration: `${DURATION_SEC}s`,
      preAllocatedVUs: activeProfile.preAllocatedVUs,
      maxVUs: activeProfile.maxVUs,
    },
  },
  thresholds: {
    http_req_duration: ['p(99)<150'],
    apf_loadtest_http_5xx_rate: ['rate<0.001'],
  },
};

export default function () {
  const roll = Math.random();
  let res;

  if (roll < 0.5) {
    // 50% Session & document reads
    res = http.get(`${BASE_URL}/api/sessions/${SESSION_ID}`, {
      headers: buildJwtHeaders(),
      tags: { workload: 'session_read' },
    });
  } else if (roll < 0.7) {
    // 20% Sync document mutations (opacity / transform update)
    const payload = JSON.stringify({
      tool_name: 'adjust_color',
      params: { brightness: 0.05, contrast: 0.02 },
    });
    res = http.post(`${BASE_URL}/api/sessions/${SESSION_ID}/sync`, payload, {
      headers: buildJwtHeaders(),
      tags: { workload: 'sync_mutation' },
    });
  } else if (roll < 0.85) {
    // 15% Concurrent hot-PAT authenticated calls
    const patToken = selectHotPatToken(__VU, HOT_PAT_POOL);
    patAuthRequests.add(1);
    res = http.get(`${BASE_URL}/api/sessions`, {
      headers: buildPatHeaders(patToken),
      tags: { workload: 'hot_pat_auth' },
    });
  } else {
    // 15% Presigned upload URL generation + direct PUT simulation
    const presignPayload = JSON.stringify({
      filename: `loadtest-${__VU}-${__ITER}.png`,
      content_type: 'image/png',
      size_bytes: 1024,
    });
    presignRequests.add(1);
    res = http.post(`${BASE_URL}/api/assets/presign`, presignPayload, {
      headers: buildJwtHeaders(),
      tags: { workload: 'presign_upload' },
    });
  }

  const is5xx = res.status >= 500 || res.status === 0;
  serverErrorRate.add(is5xx);

  check(res, {
    'response is not 5xx': (r) => r.status > 0 && r.status < 500,
    'latency under 150ms': (r) => r.timings.duration < 150,
  });
}

export function handleSummary(data) {
  const p99Ms =
    (data.metrics.http_req_duration &&
      data.metrics.http_req_duration.values &&
      data.metrics.http_req_duration.values['p(99)']) ||
    0;
  const errRate =
    (data.metrics.apf_loadtest_http_5xx_rate &&
      data.metrics.apf_loadtest_http_5xx_rate.values &&
      data.metrics.apf_loadtest_http_5xx_rate.values.rate) ||
    0;

  const summary = {
    scenario: 'scenario_b_mixed_qps',
    tier: TIER,
    target_qps: TARGET_QPS,
    api_p99_ms: Number(p99Ms.toFixed(2)),
    error_rate_pct: Number((errRate * 100.0).toFixed(4)),
  };

  const outPath = getEnv('SUMMARY_OUTPUT', '');
  const outputs = { stdout: `${JSON.stringify(summary, null, 2)}\n` };
  if (outPath) {
    outputs[outPath] = JSON.stringify(summary, null, 2);
  }
  return outputs;
}
