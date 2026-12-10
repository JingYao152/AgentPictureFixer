import type React from "react";
import { useEffect, useRef } from "react";
import { useTranslation } from "react-i18next";
import type { LayerNode } from "../../api/generated/types.gen";
import { useViewportStore } from "../../stores/useViewportStore";

export interface TextEditOverlayProps {
  layer: LayerNode;
  onChange: (text: string) => void;
  onCommit: () => void;
  onCancel: () => void;
}

export function TextEditOverlay({ layer, onChange, onCommit, onCancel }: TextEditOverlayProps) {
  const { t } = useTranslation();
  const zoom = useViewportStore((state) => state.zoom);
  const pan = useViewportStore((state) => state.pan);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const composingRef = useRef(false);
  const doneRef = useRef(false);

  useEffect(() => {
    const node = textareaRef.current;
    if (!node) return;
    // Focus after the click that created the layer finishes, otherwise the
    // browser's default focus handling immediately blurs the new textarea.
    const timer = window.setTimeout(() => {
      node.focus();
      node.setSelectionRange(node.value.length, node.value.length);
    }, 0);
    return () => window.clearTimeout(timer);
  }, []);

  const transform = layer.transform || {};
  const scaleX = (transform.scale_x ?? 1) * (transform.flip_x ? -1 : 1);
  const scaleY = (transform.scale_y ?? 1) * (transform.flip_y ? -1 : 1);
  const rotation = transform.rotation ?? 0;
  const fontSize = (layer.font_size ?? 32) * zoom;
  const value = layer.text_content ?? "";
  const longestLine = Math.max(1, ...value.split("\n").map((line) => line.length));
  const width = Math.max(120, longestLine * fontSize * 0.62 + 24);
  const rows = Math.max(1, value.split("\n").length);

  const finish = (commit: boolean) => {
    if (doneRef.current) return;
    doneRef.current = true;
    if (commit) {
      onCommit();
    } else {
      onCancel();
    }
  };

  return (
    <textarea
      ref={textareaRef}
      data-testid="text-edit-overlay"
      aria-label={t("canvas.textPlaceholder")}
      value={value}
      rows={rows}
      spellCheck={false}
      placeholder={t("canvas.textPlaceholder")}
      onChange={(e) => onChange(e.target.value)}
      onBlur={() => finish(true)}
      onKeyDown={(e: React.KeyboardEvent<HTMLTextAreaElement>) => {
        if (e.key === "Escape") {
          e.preventDefault();
          finish(false);
          return;
        }
        if (
          e.key === "Enter" &&
          !e.shiftKey &&
          !e.nativeEvent.isComposing &&
          !composingRef.current
        ) {
          e.preventDefault();
          finish(true);
        }
      }}
      onCompositionStart={() => {
        composingRef.current = true;
      }}
      onCompositionEnd={() => {
        composingRef.current = false;
      }}
      style={{
        position: "absolute",
        left: pan.x + (transform.x ?? 0) * zoom,
        top: pan.y + (transform.y ?? 0) * zoom,
        width,
        transform: `rotate(${rotation}deg) scale(${scaleX}, ${scaleY})`,
        transformOrigin: "left top",
        fontFamily: layer.font_family || "Inter",
        fontSize,
        color: layer.font_color || "#FFFFFF",
        lineHeight: 1.2,
        padding: 0,
        margin: 0,
        border: "1px dashed var(--color-accent-blue)",
        outline: "none",
        background: "transparent",
        resize: "none",
        overflow: "hidden",
        whiteSpace: "pre",
        zIndex: 30,
      }}
    />
  );
}

export default TextEditOverlay;
