import { useEffect, useMemo, useState } from "react";
import { Image as KonvaImage, Layer } from "react-konva";
import { useThemeColors } from "./useThemeColors";

export interface CommittedSelectionOverlayProps {
  url: string | null;
  width: number;
  height: number;
}

/** Renders the committed mask as a tinted, semi-transparent overlay. */
export function CommittedSelectionOverlay({ url, width, height }: CommittedSelectionOverlayProps) {
  const themeColors = useThemeColors();
  const [image, setImage] = useState<HTMLImageElement | null>(null);

  useEffect(() => {
    if (!url) {
      setImage(null);
      return;
    }
    const element = new Image();
    element.crossOrigin = "anonymous";
    element.src = url;
    element.onload = () => setImage(element);
    element.onerror = () => setImage(null);
    return () => {
      element.onload = null;
      element.onerror = null;
    };
  }, [url]);

  const tinted = useMemo(() => {
    if (!image) return null;
    const canvas = document.createElement("canvas");
    canvas.width = image.naturalWidth || width;
    canvas.height = image.naturalHeight || height;
    const ctx = canvas.getContext("2d");
    if (!ctx) return null;
    ctx.drawImage(image, 0, 0, canvas.width, canvas.height);
    ctx.globalCompositeOperation = "source-in";
    ctx.fillStyle = themeColors.selection;
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    return canvas;
  }, [image, themeColors.selection, width, height]);

  if (!tinted) return null;

  return (
    <Layer listening={false}>
      <KonvaImage image={tinted} x={0} y={0} width={width} height={height} opacity={0.35} />
    </Layer>
  );
}

export default CommittedSelectionOverlay;
