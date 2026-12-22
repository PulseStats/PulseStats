/**
 * Normal or Advanced (developer) mode of the panel, chosen by the visitor and remembered by the browser.
 *
 * Normal is for a manager who does not write expressions: a page shows names, plain words and numbers to change.
 * Advanced shows everything a developer works with: config keys, expressions, if / elif / else conditions, what reads
 * what, and the actions that add, delete or copy. A page asks `useUiMode()` and shows its Advanced parts only then.
 */
import { useSyncExternalStore } from "react";

export type UiMode = "normal" | "advanced";

export const UI_MODE_KEY = "pulsestats.uiMode";

const listeners = new Set<() => void>();

function read(): UiMode {
  try {
    return localStorage.getItem(UI_MODE_KEY) === "advanced" ? "advanced" : "normal";
  } catch {
    return "normal";
  }
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  // another tab switched: follow it
  const onStorage = (event: StorageEvent) => event.key === UI_MODE_KEY && listener();
  window.addEventListener("storage", onStorage);
  return () => {
    listeners.delete(listener);
    window.removeEventListener("storage", onStorage);
  };
}

export function setUiMode(mode: UiMode): void {
  try {
    localStorage.setItem(UI_MODE_KEY, mode);
  } catch {
    // private browsing without storage: the mode lasts until the page is reloaded
  }
  listeners.forEach((listener) => listener());
}

/** `const [mode, setMode] = useUiMode()`; `mode === "advanced"` shows a page's developer parts. */
export function useUiMode(): [UiMode, (mode: UiMode) => void] {
  return [useSyncExternalStore(subscribe, read, () => "normal" as UiMode), setUiMode];
}
