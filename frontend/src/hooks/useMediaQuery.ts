import { useCallback, useSyncExternalStore } from "react";

type MediaListener = () => void;

interface MediaQueryEntry {
  mql: MediaQueryList;
  listeners: Set<MediaListener>;
  handleChange: () => void;
}

const mediaQueryRegistry = new Map<string, MediaQueryEntry>();

function getOrCreateEntry(query: string): MediaQueryEntry | null {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
    return null;
  }

  const existing = mediaQueryRegistry.get(query);
  if (existing) {
    return existing;
  }

  const mql = window.matchMedia(query);
  const listeners = new Set<MediaListener>();
  const handleChange = () => {
    for (const listener of [...listeners]) {
      listener();
    }
  };

  if (typeof mql.addEventListener === "function") {
    mql.addEventListener("change", handleChange);
  } else {
    mql.addListener(handleChange);
  }

  const entry: MediaQueryEntry = { mql, listeners, handleChange };
  mediaQueryRegistry.set(query, entry);
  return entry;
}

/**
 * Subscribe to a CSS media query using `useSyncExternalStore` with a jsdom/SSR-safe fallback.
 * Shares a single `MediaQueryList` listener per query string and returns `defaultMatches`
 * (defaults to `true`) when `window.matchMedia` is unavailable.
 */
export function useMediaQuery(query: string, defaultMatches = true): boolean {
  const subscribe = useCallback(
    (onStoreChange: () => void) => {
      const entry = getOrCreateEntry(query);
      if (!entry) {
        return () => {};
      }

      entry.listeners.add(onStoreChange);
      return () => {
        entry.listeners.delete(onStoreChange);
        if (entry.listeners.size === 0) {
          if (typeof entry.mql.removeEventListener === "function") {
            entry.mql.removeEventListener("change", entry.handleChange);
          } else {
            entry.mql.removeListener(entry.handleChange);
          }
          mediaQueryRegistry.delete(query);
        }
      };
    },
    [query],
  );

  const getSnapshot = useCallback(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
      return defaultMatches;
    }
    return window.matchMedia(query).matches;
  }, [query, defaultMatches]);

  const getServerSnapshot = useCallback(() => defaultMatches, [defaultMatches]);

  return useSyncExternalStore(subscribe, getSnapshot, getServerSnapshot);
}
