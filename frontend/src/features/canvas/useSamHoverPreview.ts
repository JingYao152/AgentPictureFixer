import { useCallback, useEffect, useRef, useState } from "react";
import { segmentEmbeddingApiSessionsSessionIdSegmentEmbeddingPost } from "../../api/generated/sdk.gen";
import {
  type SamEmbeddingPayload,
  type SamExecutionProvider,
  SamOnnxDecoderClient,
  loadBrowserOnnxRuntime,
  renderMaskLogitsToCanvas,
} from "./samOnnxPreview";

export type SamPreviewStatus = "idle" | "loading" | "ready" | "fallback";

const HOVER_THROTTLE_MS = 60;

interface UseSamHoverPreviewOptions {
  sessionId: string | null;
  layerId: string | null;
  enabled: boolean;
}

/**
 * Manages cached SAM embedding loading and throttled browser-side ONNX hover previews.
 * Falls back silently to `status="fallback"` whenever local SAM or browser ONNX runtime
 * is unavailable so server-side `segment-point` continues working uninterrupted.
 */
export function useSamHoverPreview({ sessionId, layerId, enabled }: UseSamHoverPreviewOptions) {
  const [status, setStatus] = useState<SamPreviewStatus>("idle");
  const [executionProvider, setExecutionProvider] = useState<SamExecutionProvider | null>(null);
  const [previewCanvas, setPreviewCanvas] = useState<HTMLCanvasElement | null>(null);
  const [previewRevision, setPreviewRevision] = useState(0);
  const [previewSize, setPreviewSize] = useState<{ width: number; height: number } | null>(null);

  const clientRef = useRef<SamOnnxDecoderClient | null>(null);
  const previewCanvasRef = useRef<HTMLCanvasElement | null>(null);
  const lastRunAtRef = useRef(0);
  const inFlightRef = useRef(false);
  const requestSeqRef = useRef(0);

  useEffect(() => {
    let cancelled = false;
    const abortController = new AbortController();

    const cleanup = () => {
      requestSeqRef.current += 1;
      clientRef.current?.dispose();
      clientRef.current = null;
      if (previewCanvasRef.current) {
        previewCanvasRef.current.width = 0;
        previewCanvasRef.current.height = 0;
        previewCanvasRef.current = null;
      }
      setExecutionProvider(null);
      setPreviewCanvas(null);
      setPreviewRevision(0);
      setPreviewSize(null);
    };

    if (!enabled || !sessionId || !layerId) {
      cleanup();
      setStatus("idle");
      return;
    }

    setStatus("loading");

    const initialize = async () => {
      try {
        const runtime = await loadBrowserOnnxRuntime();
        if (cancelled || abortController.signal.aborted) return;
        if (!runtime) {
          setStatus("fallback");
          return;
        }
        const res = await segmentEmbeddingApiSessionsSessionIdSegmentEmbeddingPost({
          path: { session_id: sessionId },
          body: { layer_id: layerId },
          signal: abortController.signal,
        });
        if (cancelled || abortController.signal.aborted) return;
        const payload = res.data as unknown as SamEmbeddingPayload | undefined;
        if (res.error || !payload?.embedding_b64) {
          setStatus("fallback");
          return;
        }
        const client = await SamOnnxDecoderClient.create(payload, { runtime });
        if (cancelled || abortController.signal.aborted) {
          client.dispose();
          return;
        }
        clientRef.current = client;
        setExecutionProvider(client.executionProvider);
        setStatus("ready");
      } catch {
        if (!cancelled && !abortController.signal.aborted) {
          setStatus("fallback");
        }
      }
    };

    void initialize();

    return () => {
      cancelled = true;
      abortController.abort();
      cleanup();
    };
  }, [enabled, layerId, sessionId]);

  const predictHoverPoint = useCallback((layerX: number, layerY: number) => {
    const client = clientRef.current;
    if (!client || inFlightRef.current) return;
    const now = performance.now();
    if (now - lastRunAtRef.current < HOVER_THROTTLE_MS) return;

    lastRunAtRef.current = now;
    inFlightRef.current = true;
    const seq = ++requestSeqRef.current;

    void client
      .decodeHoverPoint(layerX, layerY)
      .then((decoded) => {
        if (requestSeqRef.current !== seq) return;
        if (!decoded) {
          setPreviewCanvas(null);
          setPreviewSize(null);
          return;
        }
        const canvas = renderMaskLogitsToCanvas(
          decoded.logits,
          decoded.width,
          decoded.height,
          0.0,
          decoded.crop,
          previewCanvasRef.current,
        );
        if (canvas) {
          previewCanvasRef.current = canvas;
          setPreviewRevision((rev) => rev + 1);
        }
        setPreviewCanvas(canvas);
        setPreviewSize(
          canvas ? { width: decoded.originalWidth, height: decoded.originalHeight } : null,
        );
      })
      .catch(() => {
        if (requestSeqRef.current !== seq) return;
        setPreviewCanvas(null);
        setPreviewSize(null);
      })
      .finally(() => {
        inFlightRef.current = false;
      });
  }, []);

  const clearPreview = useCallback(() => {
    requestSeqRef.current += 1;
    setPreviewCanvas(null);
    setPreviewSize(null);
  }, []);

  return {
    status,
    executionProvider,
    previewCanvas,
    previewRevision,
    previewSize,
    predictHoverPoint,
    clearPreview,
  };
}
