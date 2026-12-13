# Design: 4-Queue ARQ Heartbeat Verification in Release Readiness CLI

## Architecture Decisions

1. **Pure stdlib RESP probing with exact status matching**
   - `_send_resp()` accumulates into a bounded `bytearray` until `b"\r\n"` is found (handling TCP chunk splits between `\r` and `\n` and capping unread line length at 64 KiB).
   - `_probe_exists_key()` accepts only exact `:1` (present) or `:0` (absent) replies; Redis errors (`-NOAUTH`, `-ERR`) or unexpected integers (`:10`) fail immediately as protocol/auth errors instead of being misclassified.

2. **Topology Detection & Anti-False-Positive Rule**
   - `split`: probes all 4 keys (`q:io_cloud:health-check`, `q:local_cv:health-check`, `q:batch_item:health-check`, `q:control:health-check`) and fails if any key is absent, naming every missing queue.
   - `unified`: probes only `arq:queue:health-check`.
   - `auto`: probes the 4 split keys first. If `any(queues.values())` is `True`, topology locks to `split` and requires all 4 keys (preventing fallback to `arq:queue:health-check` or false positives when 1–3 workers are down). Only when all 4 split keys are absent does `auto` fall back to `arq:queue:health-check`.

3. **Structured Observability & Backward Compatibility**
   - `probe_redis_arq_heartbeat_status()` returns `(ok, message, details)` with `requested_topology`, `detected_topology`, `queues`, and `missing_queues`, which `check_migrations_and_worker()` stores in `CheckResult.details`.
   - `probe_redis_arq_heartbeat()` remains a thin `(ok, message)` wrapper for backward compatibility.
