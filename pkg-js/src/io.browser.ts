// Filesystem and environment seam (browser stub).
//
// The browser build aliases "./io" to this file (see tsup.browser.config.ts), so
// nothing in the browser bundle imports node:fs, node:zlib, or any other Node
// builtin. There is no filesystem here: cache mode is Node-only and throws
// MissingDependencyError, while pattern mode (pure logic) and remote mode (fetch)
// work unchanged. The remote on-disk response cache turns into a no-op, so every
// remote check goes to the network.

/** True when a real filesystem is available (never, in the browser). */
export const HAS_FS = false;

/** No bundled snapshots without a filesystem. */
export function bundledSnapshotsDir(): string {
  return "";
}

/** A nominal cache path; nothing is read from or written to it in the browser. */
export function cacheBaseDir(): string {
  return "/biobouncer-cache";
}

/** Environment variables are not available in the browser. */
export function env(_name: string): string | undefined {
  return undefined;
}

/** Nothing exists on a filesystem that is not there. */
export function existsSync(_path: string): boolean {
  return false;
}

/** No directories without a filesystem. */
export function isDirectory(_path: string): boolean {
  return false;
}

/** No directories to list without a filesystem. */
export function readdir(_path: string): string[] {
  return [];
}

/** No files, so no stamps. */
export function fileStamp(_path: string): string | null {
  return null;
}

/** Only the disk cache uses the hash, and the browser build has no disk cache. */
export function sha256Hex(_text: string): string {
  throw new Error("hashing for the disk cache is not available in the browser");
}

/** Show a warning on the console, when there is one. The type is not shown. */
export function emitWarning(message: string, _type = "BiobouncerWarning"): void {
  globalThis.console?.warn?.(message);
}

/** Reachable only after existsSync, which is always false here, so this never runs. */
export function readText(_path: string, _gz: boolean): string {
  throw new Error("filesystem access is not available in the browser");
}

/** No files to read; the remote cache is always a miss in the browser. */
export function readTextIfExists(_path: string): string | null {
  return null;
}

/** Writes are dropped: the remote on-disk cache is a no-op in the browser. */
export function writeTextEnsuringDir(_path: string, _data: string): void {
  // no-op
}

/** Never reached: pull() checks HAS_FS first and throws in the browser. */
export function writeTextAtomic(_path: string, _data: string): void {
  throw new Error("filesystem access is not available in the browser");
}

/** Join path segments with "/", collapsing redundant separators. */
export function join(...parts: string[]): string {
  return parts
    .filter((p) => p !== "")
    .join("/")
    .replace(/\/{2,}/g, "/");
}
