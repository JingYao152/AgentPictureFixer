import net from "node:net";

const API_URL = process.env.E2E_API_URL ?? "http://127.0.0.1:8000/api/health";
const FRONTEND_URL =
  process.env.E2E_FRONTEND_URL ?? process.env.PLAYWRIGHT_BASE_URL ?? "http://127.0.0.1:5173";
const REDIS_HOST = process.env.E2E_REDIS_HOST ?? "127.0.0.1";
const REDIS_PORT = Number(process.env.E2E_REDIS_PORT ?? "6379");

function redisCommand(parts: string[]): Promise<string> {
  return new Promise((resolve, reject) => {
    let settled = false;
    const socket = net.createConnection({ host: REDIS_HOST, port: REDIS_PORT });
    const timer = setTimeout(() => {
      if (settled) return;
      settled = true;
      socket.destroy();
      reject(new Error("Redis command timed out"));
    }, 3000);
    socket.on("connect", () => {
      const body = parts.map((part) => `$${Buffer.byteLength(part)}\r\n${part}\r\n`).join("");
      socket.write(`*${parts.length}\r\n${body}`);
    });
    let data = "";
    socket.on("data", (chunk) => {
      data += chunk.toString();
      if (!settled) {
        settled = true;
        clearTimeout(timer);
        socket.destroy();
        resolve(data);
      }
    });
    socket.on("end", () => {
      if (!settled) {
        settled = true;
        clearTimeout(timer);
        resolve(data);
      }
    });
    socket.on("error", (error) => {
      if (!settled) {
        settled = true;
        clearTimeout(timer);
        reject(error);
      }
    });
  });
}

async function reachable(url: string): Promise<boolean> {
  try {
    const response = await fetch(url, { signal: AbortSignal.timeout(3000) });
    return response.ok;
  } catch {
    return false;
  }
}

export async function stackProblems(): Promise<string[]> {
  const problems: string[] = [];
  if (!(await reachable(FRONTEND_URL))) {
    problems.push(`frontend is not running on ${FRONTEND_URL}`);
  }
  if (!(await reachable(API_URL))) {
    problems.push(`backend is not running on ${API_URL}`);
  }
  try {
    const health = await redisCommand(["EXISTS", "arq:queue:health-check"]);
    if (!health.startsWith(":1")) {
      problems.push("ARQ worker is not running");
    }
  } catch {
    problems.push("Redis is unreachable");
  }
  if (problems.length > 0) {
    problems.push(
      "start with: just dev-backend; cd backend && uv run arq app.worker.worker.WorkerSettings; just dev-frontend",
    );
    if (process.env.E2E_REQUIRE_STACK === "1") {
      throw new Error(`E2E_REQUIRE_STACK=1 and stack is not ready:\n${problems.join("\n")}`);
    }
  }
  return problems;
}
