import { spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";

const projectRoot = process.cwd();
const lockDir = path.join(projectRoot, ".next-build-lock");
const pidFile = path.join(lockDir, "pid");
const nextBin = path.join(projectRoot, "node_modules", "next", "dist", "bin", "next");

function isPidAlive(pid) {
  if (!Number.isInteger(pid) || pid <= 0) return false;
  try {
    process.kill(pid, 0);
    return true;
  } catch (err) {
    return err?.code === "EPERM";
  }
}

function sleep(ms) {
  Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, ms);
}

function acquireLock(timeoutMs = 180_000) {
  const deadline = Date.now() + timeoutMs;
  while (true) {
    try {
      fs.mkdirSync(lockDir);
      fs.writeFileSync(pidFile, String(process.pid), "utf8");
      return;
    } catch (err) {
      if (err?.code !== "EEXIST") throw err;
      try {
        const raw = fs.readFileSync(pidFile, "utf8").trim();
        const ownerPid = Number.parseInt(raw, 10);
        if (raw && !isPidAlive(ownerPid)) {
          fs.rmSync(lockDir, { recursive: true, force: true });
          continue;
        }
      } catch {
        // Lock dir may have just been created or removed; retry shortly.
      }
      if (Date.now() >= deadline) {
        throw new Error(`Timed out waiting for Next.js build lock at ${lockDir}`);
      }
      sleep(200);
    }
  }
}

function releaseLock() {
  fs.rmSync(lockDir, { recursive: true, force: true });
}

acquireLock();
try {
  const result = spawnSync(process.execPath, [nextBin, "build"], {
    cwd: projectRoot,
    stdio: "inherit",
    env: process.env,
  });
  if (result.error) {
    throw result.error;
  }
  process.exit(result.status ?? 1);
} finally {
  releaseLock();
}
