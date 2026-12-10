import type { ParseKeys } from "i18next";
import { Brush, Crop, Hand, MousePointer2, Pipette, Type } from "lucide-react";
import { useTranslation } from "react-i18next";
import { GlassIsland } from "../../components/ui/GlassIsland";
import { type CanvasTool, useViewportStore } from "../../stores/useViewportStore";

interface ToolItem {
  id: CanvasTool;
  labelKey: ParseKeys;
  icon: typeof MousePointer2;
}

const TOOLS: ToolItem[] = [
  { id: "select", labelKey: "toolbox.select", icon: MousePointer2 },
  { id: "hand", labelKey: "toolbox.hand", icon: Hand },
  { id: "crop", labelKey: "toolbox.crop", icon: Crop },
  { id: "text", labelKey: "toolbox.text", icon: Type },
  { id: "eyedropper", labelKey: "toolbox.eyedropper", icon: Pipette },
  { id: "brush", labelKey: "toolbox.brush", icon: Brush },
];

export function Toolbox() {
  const { t } = useTranslation();
  const activeTool = useViewportStore((state) => state.activeTool);
  const setActiveTool = useViewportStore((state) => state.setActiveTool);

  return (
    <GlassIsland
      className="studio-tools fixed left-3 min-[600px]:left-4 top-1/2 -translate-y-1/2 z-40 flex flex-col gap-1 min-[600px]:gap-1.5 p-1 min-[600px]:p-1.5"
      initial={{ x: -20, opacity: 0 }}
      animate={{ x: 0, opacity: 1 }}
    >
      {TOOLS.map((tool) => {
        const Icon = tool.icon;
        const isActive = activeTool === tool.id;

        return (
          <button
            key={tool.id}
            type="button"
            onClick={() => setActiveTool(tool.id)}
            className={`relative flex min-h-[36px] min-w-[36px] min-[600px]:min-h-0 min-[600px]:min-w-0 items-center justify-center p-2 min-[600px]:p-2.5 rounded-[var(--radius-control)] transition-colors group ${
              isActive
                ? "bg-[var(--color-accent-blue)] text-[var(--color-text-on-accent)] shadow-sm"
                : "text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)] hover:bg-[var(--color-surface-hover)]"
            }`}
            title={t(tool.labelKey)}
            aria-label={t(tool.labelKey)}
          >
            <Icon className="w-4 h-4" />
          </button>
        );
      })}
    </GlassIsland>
  );
}

export default Toolbox;
