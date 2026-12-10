type MediaListener = (event: MediaQueryListEvent) => void;

const DARK_QUERY = "(prefers-color-scheme: dark)";
const listenersByQuery = new Map<string, Set<MediaListener>>();
const lastMatchByQuery = new Map<string, boolean>();
let systemPrefersDark = true;
let viewportWidth = 1280;

function evaluateQuery(query: string): boolean {
  if (query === DARK_QUERY) {
    return systemPrefersDark;
  }
  const minMatch = query.match(/^\(min-width:\s*(\d+(?:\.\d+)?)px\)$/);
  if (minMatch) {
    return viewportWidth >= Number.parseFloat(minMatch[1]);
  }
  const maxMatch = query.match(/^\(max-width:\s*(\d+(?:\.\d+)?)px\)$/);
  if (maxMatch) {
    return viewportWidth <= Number.parseFloat(maxMatch[1]);
  }
  return false;
}

function notifyChangedQueries(): void {
  for (const [query, listeners] of listenersByQuery.entries()) {
    const nextMatches = evaluateQuery(query);
    const prevMatches = lastMatchByQuery.get(query);
    if (prevMatches === nextMatches) {
      continue;
    }
    lastMatchByQuery.set(query, nextMatches);
    const event = { matches: nextMatches, media: query } as MediaQueryListEvent;
    for (const listener of [...listeners]) {
      listener(event);
    }
  }
}

export function setSystemPrefersDark(value: boolean): void {
  systemPrefersDark = value;
  const listeners = listenersByQuery.get(DARK_QUERY);
  if (!listeners) return;
  const prev = lastMatchByQuery.get(DARK_QUERY);
  if (prev === value) return;
  lastMatchByQuery.set(DARK_QUERY, value);
  const event = { matches: value, media: DARK_QUERY } as MediaQueryListEvent;
  for (const listener of [...listeners]) listener(event);
}

export function setViewportWidth(width: number): void {
  viewportWidth = width;
  notifyChangedQueries();
}

export function resetMatchMedia(): void {
  systemPrefersDark = true;
  viewportWidth = 1280;
  listenersByQuery.clear();
  lastMatchByQuery.clear();
  installMatchMedia();
}

export function installMatchMedia(): void {
  Object.defineProperty(window, "matchMedia", {
    configurable: true,
    writable: true,
    value: (query: string) => {
      const getSet = () => {
        let set = listenersByQuery.get(query);
        if (!set) {
          set = new Set<MediaListener>();
          listenersByQuery.set(query, set);
        }
        if (!lastMatchByQuery.has(query)) {
          lastMatchByQuery.set(query, evaluateQuery(query));
        }
        return set;
      };
      return {
        get matches() {
          return evaluateQuery(query);
        },
        media: query,
        onchange: null,
        addEventListener: (_type: string, listener: MediaListener) => {
          getSet().add(listener);
        },
        removeEventListener: (_type: string, listener: MediaListener) => {
          listenersByQuery.get(query)?.delete(listener);
        },
        addListener: (listener: MediaListener) => {
          getSet().add(listener);
        },
        removeListener: (listener: MediaListener) => {
          listenersByQuery.get(query)?.delete(listener);
        },
        dispatchEvent: () => false,
      } as unknown as MediaQueryList;
    },
  });
}
