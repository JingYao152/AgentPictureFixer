import type { ReactNode } from "react";
import type { ColorAdjustments } from "../../api/generated/types.gen";

export type CommandGroupId = "tools" | "view" | "edit" | "presets" | "agent" | "preferences";

export interface StudioCommandItem {
  id: string;
  group: CommandGroupId;
  groupLabel: string;
  label: string;
  description?: string;
  keywords: string[];
  /** Canonical macOS-style shortcut notation (e.g. "⌘K", "⇧⌘Z", "V"). */
  shortcut?: string;
  icon?: ReactNode;
  disabled?: boolean;
  active?: boolean;
  onSelect: () => void;
}

/** Detect macOS/iOS platforms safely (compatible with SSR and jsdom). */
export function isMacPlatform(): boolean {
  if (typeof navigator === "undefined") return true;
  const nav = navigator as Navigator & { userAgentData?: { platform?: string } };
  const platform = nav.userAgentData?.platform ?? navigator.platform ?? navigator.userAgent ?? "";
  return /mac|iphone|ipad|ipod/i.test(platform);
}

/** Format canonical macOS shortcut tokens for the active OS platform. */
export function formatShortcut(shortcut: string, isMac: boolean = isMacPlatform()): string {
  if (isMac) return shortcut;
  return shortcut.replace(/⇧/g, "Shift+").replace(/⌘/g, "Ctrl+").replace(/⌥/g, "Alt+");
}

/** Return true when a raster layer has at least one non-zero color adjustment. */
export function hasNonDefaultAdjustments(
  adjustments: ColorAdjustments | null | undefined,
): boolean {
  if (!adjustments) return false;
  return Object.values(adjustments).some(
    (value) => typeof value === "number" && Number.isFinite(value) && value !== 0,
  );
}

/**
 * Case-insensitive multi-token filter across label, description, groupLabel,
 * keywords, and shortcut. Every whitespace-separated token must match at least
 * one searchable field.
 */
export function filterCommands(
  items: readonly StudioCommandItem[],
  query: string,
): StudioCommandItem[] {
  const normalized = query.trim().toLowerCase();
  if (!normalized) return [...items];

  const tokens = normalized.split(/\s+/).filter(Boolean);
  if (tokens.length === 0) return [...items];

  const scored: Array<{ item: StudioCommandItem; score: number; index: number }> = [];

  for (let index = 0; index < items.length; index++) {
    const item = items[index];
    const label = item.label.toLowerCase();
    const description = (item.description ?? "").toLowerCase();
    const groupLabel = item.groupLabel.toLowerCase();
    const shortcut = (item.shortcut ?? "").toLowerCase();
    const keywords = item.keywords.map((k) => k.toLowerCase());

    const haystack = [label, description, groupLabel, shortcut, ...keywords].join(" ");
    if (!tokens.every((token) => haystack.includes(token))) {
      continue;
    }

    let score = 0;
    if (label === normalized) score += 100;
    else if (label.startsWith(normalized)) score += 60;
    else if (label.includes(normalized)) score += 35;

    if (keywords.some((k) => k === normalized)) score += 50;
    else if (keywords.some((k) => k.startsWith(normalized))) score += 25;

    if (item.disabled) score -= 20;

    scored.push({ item, score, index });
  }

  scored.sort((a, b) => b.score - a.score || a.index - b.index);
  return scored.map((entry) => entry.item);
}
