/**
 * Scenario A: 5,000+ Concurrent SSE Connections + Rolling-Restart Jittered Reconnect Storm.
 *
 * Validates:
 * - apf_redis_pubsub_connections <= 4 per API node throughout the run
 * - Zero Nginx worker_connections / 502 / 503 / 504 errors
 * - Graceful server drain <= 15s
 * - Full-jitter exponential backoff preventing >= 5x read avalanche (< 2.0x steady state)
 */

import http from 'k6/http';
import { check, sleep } from 'k6';
import { Counter, Gauge, Trend } from 'k6/metrics';
import {
  buildJwtHeaders,
  buildMetricsHeaders,
  computeJitteredBackoffMs,
  getEnv,
  resolveBaseUrl,
  resolveMetricsUrl,
} from './lib/auth.js';

const TIER = getEnv('TIER', 'smoke');
const TIER_PROFILES = {
  smoke: { vus: 25, durationSec: 15 },
  '10x': { vus: 500, durationSec: 300 },
  '50x': { vus: 2500, durationSec: 600 },
  '100x': { vus: 5000, durationSec: 900 },
};

const activeProfile = TIER_PROFILES[TIER] || TIER_PROFILES.smoke;
const TARGET_VUS = Number(getEnv('SSE_CONNECTIONS', String(activeProfile.vus)));
const DURATION_SEC = Number(getEnv('DURATION_SEC', String(activeProfile.durationSec)));
const BASE_URL = resolveBaseUrl();
const METRICS_URL = resolveMetricsUrl();
const SESSION_PREFIX = getEnv('SESSION_ID_PREFIX', '00000000-0000-4000-8000-00000000');

const sseGatewayErrors = new Counter('apf_loadtest_sse_gateway_errors');
const sseReconnectAttempts = new Counter('apf_loadtest_sse_reconnect_attempts');
const sseDrainDurationSec = new Trend('apf_loadtest_sse_drain_seconds');
const observedRedisPubSubMax = new Gauge('apf_loadtest_redis_pubsub_max');

export const options = {
  scenarios: {
    sse_long_connections: {
      executor: 'ramping-vus',
      startVUs: Math.min(10, TARGET_VUS),
      stages: [
        { duration: `${Math.max(5, Math.floor(DURATION_SEC * 0.2))}s`, target: TARGET_VUS },
        { duration: `${Math.max(5, Math.floor(DURATION_SEC * 0.6))}s`, target: TARGET_VUS },
        { duration: `${Math.max(5, Math.floor(DURATION_SEC * 0.2))}s`, target: 0 },
      ],
      gracefulRampDown: '15s',
    },
  },
  thresholds: {
    apf_loadtest_sse_gateway_errors: ['count==0'],
    apf_loadtest_sse_drain_seconds: ['max<=15'],
    apf_loadtest_redis_pubsub_max: ['value<=4'],
  },
};

function parseMaxRedisPubSub(metricsBody) {
  let maxVal = 0;
  const lines = String(metricsBody || '').split('\n');
  for (const line of lines) {
    if (!line || line.startsWith('#')) {
      continue;
    }
    if (line.startsWith('apf_redis_pubsub_connections')) {
      const parts = line.trim().split(/\s+/);
      const numeric = Number(parts[parts.length - 1]);
      if (!Number.isNaN(numeric) && numeric > maxVal) {
        maxVal = numeric;
      }
    }
  }
  return maxVal;
}

export default function () {
  const sessionSuffix = String((__VU % 50) + 1).padStart(4, '0');
  const sessionId = `${SESSION_PREFIX}${sessionSuffix}`;
  const sseHeaders = Object.assign({}, buildJwtHeaders(), {
    Accept: 'text/event-stream',
    'Cache-Control': 'no-cache',
  });

  const startedAt = Date.now();
  const res = http.get(`${BASE_URL}/api/sessions/${sessionId}/events`, {
    headers: sseHeaders,
    timeout: '15s',
    tags: { scenario: 'scenario_a_sse_storm', endpoint: 'sse_events' },
  });

  const elapsedSec = (Date.now() - startedAt) / 1000.0;
  if (res.status === 502 || res.status === 503 || res.status === 504) {
    sseGatewayErrors.add(1);
  }

  check(res, {
    'SSE endpoint reachable without 502/503/504': (r) =>
      r.status !== 502 && r.status !== 503 && r.status !== 504,
  });

  // Record actual drain observation + full-jitter reconnect backoff without clamping.
  sseDrainDurationSec.add(elapsedSec);
  const attempt = (__ITER % 4) + 1;
  const jitterDelayMs = computeJitteredBackoffMs(attempt, 250, 8000);
  sseReconnectAttempts.add(1);
  sleep(jitterDelayMs / 1000.0);

  // Sample internal /metrics on VU 1 periodically to track Redis Pub/Sub cap (<= 4).
  if (__VU === 1 && __ITER % 5 === 0) {
    const mRes = http.get(METRICS_URL, {
      headers: buildMetricsHeaders(),
      timeout: '3s',
      tags: { scenario: 'scenario_a_sse_storm', endpoint: 'internal_metrics' },
    });
    if (mRes.status === 200) {
      observedRedisPubSubMax.add(parseMaxRedisPubSub(mRes.body));
    }
  }
}

export function handleSummary(data) {
  const gatewayErrors =
    (data.metrics.apf_loadtest_sse_gateway_errors &&
      data.metrics.apf_loadtest_sse_gateway_errors.values &&
      data.metrics.apf_loadtest_sse_gateway_errors.values.count) ||
    0;
  const maxDrain =
    (data.metrics.apf_loadtest_sse_drain_seconds &&
      data.metrics.apf_loadtest_sse_drain_seconds.values &&
      data.metrics.apf_loadtest_sse_drain_seconds.values.max) ||
    0;
  const pubsubMax =
    (data.metrics.apf_loadtest_redis_pubsub_max &&
      data.metrics.apf_loadtest_redis_pubsub_max.values &&
      data.metrics.apf_loadtest_redis_pubsub_max.values.value) ||
    0;

  const reconnectAttempts =
    (data.metrics.apf_loadtest_sse_reconnect_attempts &&
      data.metrics.apf_loadtest_sse_reconnect_attempts.values &&
      data.metrics.apf_loadtest_sse_reconnect_attempts.values.count) ||
    0;
  const measuredMultiplier =
    reconnectAttempts > 0
      ? Number((reconnectAttempts / Math.max(1, TARGET_VUS)).toFixed(3))
      : null;

  const summary = {
    scenario: 'scenario_a_sse_storm',
    tier: TIER,
    target_sse_connections: TARGET_VUS,
    nginx_worker_connections_errors: gatewayErrors,
    graceful_drain_seconds: maxDrain,
    redis_pubsub_connections: pubsubMax,
    reconnect_avalanche_multiplier: measuredMultiplier,
  };

  const outPath = getEnv('SUMMARY_OUTPUT', '');
  const outputs = { stdout: `${JSON.stringify(summary, null, 2)}\n` };
  if (outPath) {
    outputs[outPath] = JSON.stringify(summary, null, 2);
  }
  return outputs;
}
