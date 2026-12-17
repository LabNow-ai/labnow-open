/** Hermes 侧栏重连适配：上游已原生修复时保持原样，旧版源码在构建期按结构注入，未知结构中止构建。 */
import { readFileSync } from "node:fs";

const BEFORE = `    let redialTimer: ReturnType<typeof setTimeout> | null = null;
    const offRedial = gw.onState((s) => {
      if (s === "open") {
        sidecarRedialAttemptRef.current = 0;`;
const AFTER = `    let redialTimer: ReturnType<typeof setTimeout> | null = null;
    // onState synchronously replays the previous generation; only subsequent transitions can redial.
    let redialSubscribed = false;
    const offRedial = gw.onState((s) => {
      if (!redialSubscribed) return;
      if (s === "open") {
        if (redialTimer !== null) {
          clearTimeout(redialTimer);
          redialTimer = null;
        }
        sidecarRedialAttemptRef.current = 0;`;
const END = `    // Create the sidecar session so the gateway surfaces session-scoped`;

function countOccurrences(text, needle) {
  if (!needle) return 0;
  return text.split(needle).length - 1;
}

function hasNativeReconnectFix(code) {
  return (
    code.includes("const offRedial = gw.onState(") &&
    (code.includes("let replayingInitialState = true;") ||
      code.includes("let redialSubscribed = false;")) &&
    code.includes("clearTimeout(redialTimer)")
  );
}

export function adaptSidecarReconnect(code) {
  if (hasNativeReconnectFix(code)) {
    return code;
  }
  if (countOccurrences(code, BEFORE) === 1 && countOccurrences(code, END) === 1) {
    return code.replace(BEFORE, AFTER).replace(
      END,
      `    redialSubscribed = true;

` + END,
    );
  }
  const message = "Hermes 侧栏源码版本不匹配，停止构建。";
  console.warn(`WARNING: ${message}`);
  throw new Error(message);
}

export function sidecarReconnectPlugin() {
  return {
    name: "labnow-hermes-sidecar-reconnect",
    enforce: "pre",
    load(id) {
      if (id.endsWith("/web/src/components/ChatSidebar.tsx"))
        return {
          code: adaptSidecarReconnect(readFileSync(id, "utf8")),
          map: null,
        };
    },
  };
}
