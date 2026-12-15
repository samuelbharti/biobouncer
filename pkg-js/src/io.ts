// Filesystem and environment seam (Node implementation).
//
// cache.ts and remote.ts reach the disk and the environment only through this
// module. The browser build swaps it for io.browser.ts (a filesystem-free stub),
// which is how the package bundles for the browser without pulling in node:fs or
// any other Node builtin. Keep this file the only place in the runtime graph that
// imports Node builtins.

import { createHash } from "node:crypto";
import {
  existsSync as fsExists,
  mkdirSync,
  readdirSync,
  readFileSync,
  renameSync,
  rmSync,
  statSync,
  writeFileSync,
} from "node:fs";
import { homedir } from "node:os";
import {
  basename as pathBasename,
  dirname as pathDirname,
  join as pathJoin,
} from "node:path";
import { fileURLToPath } from "node:url";
import { gunzipSync } from "node:zlib";

/** True when a real filesystem is available (always, in Node). */
export const HAS_FS = true;

/** Absolute path to the snapshots that ship beside the built package. */
export function bundledSnapshotsDir(): string {
  return fileURLToPath(new URL("./_data/snapshots", import.meta.url));
}

/**
 * The snapshot cache directory: BIOBOUNCER_CACHE_DIR, else the platform default.
 * The default is the folder Python's `platformdirs.user_cache_dir("biobouncer")`
 * gives, so both packages share one cache: `%LOCALAPPDATA%\biobouncer\biobouncer\Cache`
 * on Windows, `~/Library/Caches/biobouncer` on macOS, and
 * `$XDG_CACHE_HOME/biobouncer` (default `~/.cache/biobouncer`) elsewhere.
 */
export function cacheBaseDir(): string {
  const override = process.env.BIOBOUNCER_CACHE_DIR;
  if (override) return override;
  const app = "biobouncer";
  const home = homedir();
  if (process.platform === "win32") {
    const local = process.env.LOCALAPPDATA;
    const base = local?.trim() ? local : pathJoin(home, "AppData", "Local");
    return pathJoin(base, app, app, "Cache");
  }
  if (process.platform === "darwin") {
    return pathJoin(home, "Library", "Caches", app);
  }
  const xdg = process.env.XDG_CACHE_HOME;
  const base = xdg?.trim() ? xdg : pathJoin(home, ".cache");
  return pathJoin(base, app);
}

/** Read an environment variable, or undefined when it is not set. */
export function env(name: string): string | undefined {
  return process.env[name];
}

/** Whether a file exists. */
export function existsSync(path: string): boolean {
  return fsExists(path);
}

/** Whether a path exists and is a directory. */
export function isDirectory(path: string): boolean {
  try {
    return statSync(path).isDirectory();
  } catch {
    return false;
  }
}

/** Directory entries, or [] when the path is missing or not a directory. */
export function readdir(path: string): string[] {
  if (!isDirectory(path)) return [];
  return readdirSync(path);
}

/** A stamp that changes when a file changes (modification time and size), or null. */
export function fileStamp(path: string): string | null {
  try {
    const st = statSync(path);
    return `${st.mtimeMs}:${st.size}`;
  } catch {
    return null;
  }
}

/** The SHA-256 of a string, UTF-8 encoded, as lowercase hex. */
export function sha256Hex(text: string): string {
  return createHash("sha256").update(text, "utf8").digest("hex");
}

/** Emit a Node process warning of the given type. */
export function emitWarning(message: string, type = "BiobouncerWarning"): void {
  process.emitWarning(message, type);
}

/** Read a text file, gunzipping first when `gz` is set. */
export function readText(path: string, gz: boolean): string {
  const buf = readFileSync(path);
  return (gz ? gunzipSync(buf) : buf).toString("utf8");
}

/** Read a text file if it exists, else null. Never throws on a missing file. */
export function readTextIfExists(path: string): string | null {
  if (!fsExists(path)) return null;
  return readFileSync(path, "utf8");
}

/** Write text, creating the parent directory first. */
export function writeTextEnsuringDir(path: string, data: string): void {
  mkdirSync(pathDirname(path), { recursive: true });
  writeFileSync(path, data);
}

const REPLACE_ATTEMPTS = 20;

/**
 * Write text atomically: write a temporary file in the same folder, then rename
 * it over the target, so a reader never sees a half-written snapshot. On Windows
 * a rename fails while another process holds the target open, so it is retried
 * for about a second before the error is thrown.
 */
export function writeTextAtomic(path: string, data: string): void {
  const dir = pathDirname(path);
  mkdirSync(dir, { recursive: true });
  const tmp = pathJoin(
    dir,
    `.${pathBasename(path)}.${process.pid}.${Date.now()}.${Math.random().toString(36).slice(2)}.tmp`,
  );
  try {
    writeFileSync(tmp, data);
    for (let attempt = 0; ; attempt++) {
      try {
        renameSync(tmp, path);
        return;
      } catch (e) {
        const code = (e as { code?: unknown }).code;
        const busy = code === "EPERM" || code === "EACCES" || code === "EBUSY";
        if (!busy || attempt + 1 >= REPLACE_ATTEMPTS) throw e;
        Atomics.wait(
          new Int32Array(new SharedArrayBuffer(4)),
          0,
          0,
          2 + Math.random() * 98,
        );
      }
    }
  } catch (e) {
    rmSync(tmp, { force: true });
    throw e;
  }
}

/** Join path segments. */
export function join(...parts: string[]): string {
  return pathJoin(...parts);
}
