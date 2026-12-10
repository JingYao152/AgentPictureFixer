import { Keyboard, Minus, Plus } from "lucide-react";
import { useMemo } from "react";
import { useTranslation } from "react-i18next";
import { GlassIsland } from "../../components/ui/GlassIsland";
import { GlassSelect } from "../../components/ui/GlassSelect";
import { useViewportStore } from "../../stores/useViewportStore";
import { isMacPlatform } from "../command-palette/commandTypes";
import { formatShortcutKeycap } from "../command-palette/shortcutCatalog";

export interface BottomBarProps {
  onZoomToFit?: () => void;
  onOpenShortcuts?: () => void;
  className?: string;
}

export function BottomBar({ onZoomToFit, onOpenShortcuts, className }: BottomBarProps) {
  const { t } = useTranslation();
  const zoom = useViewportStore((state) => state.zoom);
  const zoomIn = useViewportStore((state) => state.zoomIn);
  const zoomOut = useViewportStore((state) => state.zoomOut);
  const zoomTo = useViewportStore((state) => state.zoomTo);
  const isMac = useMemo(() => isMacPlatform(), []);
  const zoomOutLabel = t("bottomBar.zoomOut", {
    shortcut: formatShortcutKeycap("⌘-", isMac),
  });
  const zoomInLabel = t("bottomBar.zoomIn", {
    shortcut: formatShortcutKeycap("⌘+", isMac),
  });

  const zoomPercent = Math.round(zoom * 100);
  const isPreset = zoomPercent === 50 || zoomPercent === 100 || zoomPercent === 200;
  const selectValue = isPreset ? (zoomPercent / 100).toFixed(1) : "custom";

  const options = [
    { value: "fit", label: t("bottomBar.fit") },
    { value: "0.5", label: "50%" },
    { value: "1.0", label: "100%" },
    { value: "2.0", label: "200%" },
  ] as const;

  const handleSelectChange = (val: string) => {
    if (val === "fit") {
      onZoomToFit?.();
    } else if (val === "0.5" || val === "1.0" || val === "2.0") {
      zoomTo(Number.parseFloat(val));
    }
  };

  return (
    <GlassIsland
      className={`studio-bottom fixed bottom-4 right-3 left-auto translate-x-0 sm:right-auto sm:left-1/2 sm:-translate-x-1/2 z-40 flex items-center gap-1 px-2 py-1 text-xs ${className || ""}`}
      initial={{ y: 20, opacity: 0 }}
      animate={{ y: 0, opacity: 1 }}
    >
      <button
        type="button"
        onClick={zoomOut}
        className="flex min-h-[36px] min-w-[36px] sm:min-h-0 sm:min-w-0 items-center justify-center p-1.5 rounded-[var(--radius-control)] hover:bg-[var(--color-surface-hover)] text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)] transition-colors"
        title={zoomOutLabel}
        aria-label={zoomOutLabel}
      >
        <Minus className="w-3.5 h-3.5" />
      </button>

      <GlassSelect
        ariaLabel={t("bottomBar.zoomPreset")}
        value={selectValue}
        displayLabel={`${zoomPercent}%`}
        options={options}
        onChange={handleSelectChange}
        placement="top"
        align="center"
        buttonClassName="min-w-[68px] justify-center border-transparent bg-transparent hover:bg-[var(--color-surface-hover)] font-mono px-2 py-1"
        menuClassName="min-w-[104px]"
      />

      <button
        type="button"
        onClick={zoomIn}
        className="flex min-h-[36px] min-w-[36px] sm:min-h-0 sm:min-w-0 items-center justify-center p-1.5 rounded-[var(--radius-control)] hover:bg-[var(--color-surface-hover)] text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)] transition-colors"
        title={zoomInLabel}
        aria-label={zoomInLabel}
      >
        <Plus className="w-3.5 h-3.5" />
      </button>

      {onOpenShortcuts && (
        <>
          <span
            aria-hidden="true"
            className="hidden sm:inline-block mx-0.5 h-3.5 w-px bg-[var(--color-border)]"
          />
          <button
            type="button"
            onClick={onOpenShortcuts}
            className="hidden sm:inline-flex items-center justify-center p-1.5 rounded-[var(--radius-control)] hover:bg-[var(--color-surface-hover)] text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)] transition-colors"
            title={t("bottomBar.shortcuts")}
            aria-label={t("bottomBar.shortcuts")}
          >
            <Keyboard className="w-3.5 h-3.5" />
          </button>
        </>
      )}
    </GlassIsland>
  );
}

export default BottomBar;
