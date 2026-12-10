/**
 * JWT & PAT authentication helpers and jittered reconnect utilities for k6 scripts.
 */

export function getEnv(name, fallback = '') {
  if (typeof __ENV !== 'undefined' && __ENV[name] !== undefined && __ENV[name] !== '') {
    return String(__ENV[name]);
  }
  return fallback;
}

export function resolveBaseUrl() {
  return getEnv('BASE_URL', 'http://127.0.0.1:8000').replace(/\/+$/, '');
}

export function resolveMetricsUrl() {
  return getEnv('METRICS_URL', 'http://api:8000/metrics');
}

export function buildJwtHeaders(token = getEnv('JWT_TOKEN', 'test-jwt-token')) {
  const headers = {
    'Content-Type': 'application/json',
    Accept: 'application/json',
  };
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }
  return headers;
}

export function buildPatHeaders(patToken = getEnv('PAT_TOKEN', 'ast_hot_key_01')) {
  return {
    'Content-Type': 'application/json',
    Accept: 'application/json',
    Authorization: `Bearer ${patToken}`,
  };
}

export function buildMetricsHeaders(token = getEnv('METRICS_BEARER_TOKEN', '')) {
  const headers = { Accept: 'text/plain' };
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }
  return headers;
}

export function parseHotPatPool() {
  const raw = getEnv('HOT_PAT_POOL', 'ast_hot_01,ast_hot_02,ast_hot_03');
  const tokens = raw
    .split(',')
    .map((item) => item.trim())
    .filter((item) => item.length > 0);
  return tokens.length > 0 ? tokens : ['ast_hot_01'];
}

export function selectHotPatToken(vuId, pool = parseHotPatPool()) {
  const idx = Math.abs(Number(vuId) || 0) % pool.length;
  return pool[idx];
}

/**
 * Full-jitter exponential backoff preventing synchronized reconnect avalanches.
 *
 * @param {number} attempt - Zero-based reconnect attempt number.
 * @param {number} baseMs - Base backoff delay in milliseconds (default 250ms).
 * @param {number} capMs - Maximum backoff delay in milliseconds (default 8000ms).
 * @returns {number} Jittered delay in milliseconds.
 */
export function computeJitteredBackoffMs(attempt, baseMs = 250, capMs = 8000) {
  const ceiling = Math.min(capMs, baseMs * Math.pow(2, Math.max(0, attempt)));
  return Math.floor(Math.random() * ceiling);
}
