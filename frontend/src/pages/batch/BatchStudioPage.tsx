import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertCircle, CheckCircle2, Layers, Loader2, XCircle } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { useSearchParams } from "react-router";
import {
  cancelBatchJobApiBatchJobsBatchIdCancelPost,
  createBatchJobApiBatchJobsPost,
  getBatchJobApiBatchJobsBatchIdGet,
  listBatchJobsApiBatchJobsGet,
  listBrandKitsApiBrandKitsGet,
  listMarketingTemplatesApiMarketingTemplatesGet,
} from "../../api/generated/sdk.gen";
import type {
  BatchJobDetailResponse,
  BatchJobResponse,
  BatchStepSpec,
  BrandKitResponse,
  MarketingTemplate,
  MarketingTemplateCatalogResponse,
} from "../../api/generated/types.gen";
import { StatusPill } from "../../components/ui/StatusPill";
import { StudioPageHeader } from "../../components/ui/StudioPageHeader";
import {
  type BatchEditableStep,
  type BatchEditableStepType,
  BatchPipelineConfigSection,
  MAX_PIPELINE_STEPS,
} from "../../features/batch/BatchPipelineConfigSection";
import { BatchProgressPanel } from "../../features/batch/BatchProgressPanel";
import {
  BatchUploadSection,
  type BatchUploadedItem,
} from "../../features/batch/BatchUploadSection";
import { BrandKitManagerModal } from "../../features/brand-kit/BrandKitManagerModal";
import { resolveErrorMessage } from "../../i18n/errorMessage";
import {
  type AssetUploadStrategy,
  BATCH_FALLBACK_THROTTLE_MS,
  BATCH_TERMINAL_STATUSES,
  EXPORT_ZIP_REVOKE_DELAY_MS,
  MAX_UPLOAD_CONCURRENCY,
  applyBatchSseEvent,
  directMultipartUploadStrategy,
  runWithConcurrency,
  validateBatchUploadFiles,
} from "./batchResilienceHelpers";

const MAX_BATCH_FILES = 20;

export interface BatchStudioPageProps {
  uploadStrategy?: AssetUploadStrategy;
}

function makeDefaultStep(stepType: BatchEditableStepType): BatchEditableStep {
  return {
    key: `${stepType}-${Math.random().toString(36).slice(2, 8)}`,
    step_type: stepType,
    prompt: "clean minimalist commercial studio backdrop",
    preset_id: "japanese-fresh",
    aspect_ratio: "1:1",
    scale: 2.0,
  };
}

export function BatchStudioPage({
  uploadStrategy = directMultipartUploadStrategy,
}: BatchStudioPageProps = {}) {
  const { t, i18n } = useTranslation();
  const [searchParams] = useSearchParams();
  const queryClient = useQueryClient();
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const createdUrlsRef = useRef<Set<string>>(new Set());
  const isMountedRef = useRef(true);
  const uploadAbortRef = useRef<AbortController | null>(null);
  const appliedUrlTemplateRef = useRef<string | null>(null);
  const isZh = i18n.language.toLowerCase().startsWith("zh");

  const [jobTitle, setJobTitle] = useState("");
  const [selectedTemplateId, setSelectedTemplateId] = useState("");
  const [selectedBrandKitId, setSelectedBrandKitId] = useState("");
  const [applyBrandLogo, setApplyBrandLogo] = useState(false);
  const [isBrandKitModalOpen, setIsBrandKitModalOpen] = useState(false);
  const [uploadedItems, setUploadedItems] = useState<BatchUploadedItem[]>([]);
  const [isUploading, setIsUploading] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);

  const [steps, setSteps] = useState<BatchEditableStep[]>([makeDefaultStep("remove_background")]);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);

  const [activeBatchId, setActiveBatchId] = useState<string | null>(null);
  const [activeBatch, setActiveBatch] = useState<BatchJobDetailResponse | null>(null);
  const [isCancelling, setIsCancelling] = useState(false);
  const [isExporting, setIsExporting] = useState(false);

  // Abort in-flight uploads and revoke any remaining preview Object URLs on unmount.
  useEffect(() => {
    isMountedRef.current = true;
    const urls = createdUrlsRef.current;
    return () => {
      isMountedRef.current = false;
      uploadAbortRef.current?.abort();
      uploadAbortRef.current = null;
      for (const url of urls) {
        URL.revokeObjectURL(url);
      }
      urls.clear();
    };
  }, []);

  const { data: recentBatches = [] } = useQuery({
    queryKey: ["batch-jobs"],
    queryFn: async () => {
      const res = await listBatchJobsApiBatchJobsGet();
      if (res.error) throw res.error;
      return (res.data as BatchJobResponse[]) ?? [];
    },
  });

  const { data: marketingTemplates = [] } = useQuery({
    queryKey: ["marketing-templates", "batch"],
    queryFn: async () => {
      const res = await listMarketingTemplatesApiMarketingTemplatesGet();
      if (res.error) throw res.error;
      const payload = res.data as MarketingTemplateCatalogResponse | undefined;
      return payload?.templates ?? [];
    },
  });

  const { data: brandKits = [] } = useQuery({
    queryKey: ["brand-kits"],
    queryFn: async () => {
      const res = await listBrandKitsApiBrandKitsGet();
      if (res.error) throw res.error;
      return (res.data as BrandKitResponse[]) ?? [];
    },
  });

  const applyTemplateToPipeline = useCallback(
    (tpl: MarketingTemplate) => {
      setSelectedTemplateId(tpl.id);
      setJobTitle(isZh ? tpl.name_zh : tpl.name_en);
      if (tpl.brand_kit_id) {
        setSelectedBrandKitId(tpl.brand_kit_id);
      }
      const nextSteps: BatchEditableStep[] = (tpl.batch_steps ?? [])
        .filter((step) => step.step_type !== "adjust_color")
        .slice(0, MAX_PIPELINE_STEPS)
        .map((step) => ({
          key: `${step.step_type}-${Math.random().toString(36).slice(2, 8)}`,
          step_type: step.step_type as BatchEditableStepType,
          prompt: step.prompt ?? "clean minimalist commercial studio backdrop",
          preset_id: step.preset_id ?? "japanese-fresh",
          aspect_ratio: step.aspect_ratio ?? tpl.aspect_ratio,
          scale: step.scale ?? 2.0,
        }));
      if (nextSteps.length > 0) {
        setSteps(nextSteps);
      }
    },
    [isZh],
  );

  useEffect(() => {
    const requestedId = searchParams.get("templateId");
    if (!requestedId || appliedUrlTemplateRef.current === requestedId) return;
    const match = marketingTemplates.find((tpl) => tpl.id === requestedId);
    if (match) {
      appliedUrlTemplateRef.current = requestedId;
      applyTemplateToPipeline(match);
    }
  }, [applyTemplateToPipeline, marketingTemplates, searchParams]);

  // Load selected batch detail and subscribe to SSE while non-terminal
  useEffect(() => {
    if (!activeBatchId) return;
    let cancelled = false;
    let eventSource: EventSource | null = null;
    let currentDetail: BatchJobDetailResponse | null = null;
    let refreshSeq = 0;
    let fallbackTimer: ReturnType<typeof setTimeout> | null = null;
    let lastFallbackAt = 0;
    const initialAbort = new AbortController();
    let fallbackAbort: AbortController | null = null;

    const clearFallbackTimer = () => {
      if (fallbackTimer !== null) {
        clearTimeout(fallbackTimer);
        fallbackTimer = null;
      }
    };

    const abortFallbackFetch = () => {
      fallbackAbort?.abort();
      fallbackAbort = null;
    };

    const fetchDetailFromServer = (isTerminalCheck: boolean) => {
      if (cancelled) return;
      abortFallbackFetch();
      const controller = new AbortController();
      fallbackAbort = controller;
      const seq = ++refreshSeq;
      void getBatchJobApiBatchJobsBatchIdGet({
        path: { batch_id: activeBatchId },
        signal: controller.signal,
      })
        .then((nextRes) => {
          if (cancelled || controller.signal.aborted || seq !== refreshSeq || !nextRes.data) {
            return;
          }
          const nextDetail = nextRes.data as unknown as BatchJobDetailResponse;
          currentDetail = nextDetail;
          setActiveBatch(nextDetail);
          if (isTerminalCheck || BATCH_TERMINAL_STATUSES.has(nextDetail.status)) {
            eventSource?.close();
            queryClient.invalidateQueries({ queryKey: ["batch-jobs"] });
          }
        })
        .catch(() => {
          // Ignore aborted or transient fallback refresh errors
        });
    };

    const scheduleFallbackRefresh = () => {
      if (cancelled) return;
      const now = Date.now();
      const elapsed = now - lastFallbackAt;
      if (elapsed >= BATCH_FALLBACK_THROTTLE_MS && fallbackTimer === null) {
        lastFallbackAt = now;
        fetchDetailFromServer(false);
        return;
      }
      if (fallbackTimer !== null) return;
      const remaining = Math.max(0, BATCH_FALLBACK_THROTTLE_MS - elapsed);
      fallbackTimer = setTimeout(() => {
        fallbackTimer = null;
        lastFallbackAt = Date.now();
        fetchDetailFromServer(false);
      }, remaining);
    };

    const loadDetail = async () => {
      const initialSeq = ++refreshSeq;
      let res: Awaited<ReturnType<typeof getBatchJobApiBatchJobsBatchIdGet>>;
      try {
        res = await getBatchJobApiBatchJobsBatchIdGet({
          path: { batch_id: activeBatchId },
          signal: initialAbort.signal,
        });
      } catch {
        return;
      }
      if (!cancelled && !initialAbort.signal.aborted && initialSeq === refreshSeq && res.data) {
        const detail = res.data as unknown as BatchJobDetailResponse;
        currentDetail = detail;
        setActiveBatch(detail);
        if (!BATCH_TERMINAL_STATUSES.has(detail.status) && typeof EventSource !== "undefined") {
          eventSource = new EventSource(`/api/batch-jobs/${activeBatchId}/events`, {
            withCredentials: true,
          });
          const handleSseEvent = (eventName: string) => (rawEvt: Event) => {
            if (cancelled) return;
            const rawData = rawEvt instanceof MessageEvent ? String(rawEvt.data ?? "") : "";
            const applied = applyBatchSseEvent(currentDetail, eventName, rawData);
            currentDetail = applied.next;
            setActiveBatch(applied.next);

            if (applied.isTerminal) {
              clearFallbackTimer();
              eventSource?.close();
              fetchDetailFromServer(true);
            } else if (applied.needsFallbackRefresh) {
              scheduleFallbackRefresh();
            }
          };

          for (const evt of [
            "snapshot",
            "batch_started",
            "item_progress",
            "item_completed",
            "item_failed",
            "batch_completed",
            "batch_cancelled",
          ]) {
            eventSource.addEventListener(evt, handleSseEvent(evt));
          }
        }
      }
    };

    void loadDetail();
    return () => {
      cancelled = true;
      initialAbort.abort();
      clearFallbackTimer();
      abortFallbackFetch();
      eventSource?.close();
    };
  }, [activeBatchId, queryClient]);

  const handleFilesSelected = async (fileList: FileList | null) => {
    if (!fileList || fileList.length === 0) return;
    setUploadError(null);

    const remaining = MAX_BATCH_FILES - uploadedItems.length;
    if (remaining <= 0) {
      setUploadError(t("batch.maxLimitError"));
      return;
    }

    const selectedFiles = Array.from(fileList).slice(0, remaining);
    const limitExceeded = fileList.length > remaining;
    const { valid, oversized, unsupported } = validateBatchUploadFiles(selectedFiles);

    const validationErrors: string[] = [];
    if (limitExceeded) {
      validationErrors.push(t("batch.maxLimitError"));
    }
    if (oversized.length > 0 || unsupported.length > 0) {
      validationErrors.push(t("batch.invalidFileError"));
    }

    if (valid.length === 0) {
      if (validationErrors.length > 0) {
        setUploadError(validationErrors.join(" "));
      }
      if (fileInputRef.current) {
        fileInputRef.current.value = "";
      }
      return;
    }

    uploadAbortRef.current?.abort();
    const controller = new AbortController();
    uploadAbortRef.current = controller;

    setIsUploading(true);
    let failedCount = 0;

    const results = await runWithConcurrency(valid, MAX_UPLOAD_CONCURRENCY, async (file) => {
      if (controller.signal.aborted || !isMountedRef.current) return null;
      try {
        const asset = await uploadStrategy.upload(file, { signal: controller.signal });
        if (controller.signal.aborted || !isMountedRef.current) {
          return null;
        }
        const previewUrl = URL.createObjectURL(file);
        if (controller.signal.aborted || !isMountedRef.current) {
          URL.revokeObjectURL(previewUrl);
          return null;
        }
        createdUrlsRef.current.add(previewUrl);
        return {
          assetId: asset.id,
          filename: file.name,
          previewUrl,
        } satisfies BatchUploadedItem;
      } catch {
        if (!controller.signal.aborted) {
          failedCount += 1;
        }
        return null;
      }
    });

    const newlyUploaded = results.filter((item): item is BatchUploadedItem => item !== null);

    if (!isMountedRef.current || controller.signal.aborted) {
      for (const item of newlyUploaded) {
        URL.revokeObjectURL(item.previewUrl);
        createdUrlsRef.current.delete(item.previewUrl);
      }
      return;
    }

    if (uploadAbortRef.current === controller) {
      uploadAbortRef.current = null;
    }

    if (newlyUploaded.length > 0) {
      setUploadedItems((prev) => [...prev, ...newlyUploaded]);
    }
    if (failedCount > 0) {
      validationErrors.push(t("batch.uploadError"));
    }
    if (validationErrors.length > 0) {
      setUploadError(validationErrors.join(" "));
    }
    setIsUploading(false);
    if (fileInputRef.current) {
      fileInputRef.current.value = "";
    }
  };

  const handleAddStep = (stepType: BatchEditableStepType) => {
    if (steps.length >= MAX_PIPELINE_STEPS) return;
    setSteps((prev) => [...prev, makeDefaultStep(stepType)]);
  };

  const handleRemoveStep = (key: string) => {
    setSteps((prev) => (prev.length > 1 ? prev.filter((s) => s.key !== key) : prev));
  };

  const handleUpdateStep = (key: string, patch: Partial<BatchEditableStep>) => {
    setSteps((prev) => prev.map((s) => (s.key === key ? { ...s, ...patch } : s)));
  };

  const handleStartBatch = async () => {
    if (uploadedItems.length === 0 || steps.length === 0 || isSubmitting) return;
    setIsSubmitting(true);
    setSubmitError(null);
    try {
      const apiSteps: BatchStepSpec[] = steps.map((step) => {
        if (step.step_type === "replace_background") {
          return {
            step_type: "replace_background",
            prompt: step.prompt.trim() || "studio background",
          };
        }
        if (step.step_type === "apply_style_preset") {
          return { step_type: "apply_style_preset", preset_id: step.preset_id };
        }
        if (step.step_type === "resize_aspect") {
          return { step_type: "resize_aspect", aspect_ratio: step.aspect_ratio };
        }
        if (step.step_type === "upscale") {
          return { step_type: "upscale", scale: step.scale };
        }
        return { step_type: "remove_background" };
      });

      const filenames: Record<string, string> = {};
      for (const item of uploadedItems) {
        filenames[item.assetId] = item.filename;
      }

      const res = await createBatchJobApiBatchJobsPost({
        body: {
          title: jobTitle.trim() || t("batch.title"),
          asset_ids: uploadedItems.map((i) => i.assetId),
          steps: apiSteps,
          filenames,
          brand_kit_id: selectedBrandKitId || null,
          apply_brand_logo: Boolean(selectedBrandKitId && applyBrandLogo),
        },
      });
      const detail = res.data as BatchJobDetailResponse | undefined;
      if (res.error || !detail?.id) {
        throw res.error ?? new Error("Failed to start batch job");
      }
      setActiveBatch(detail);
      setActiveBatchId(detail.id);
      queryClient.invalidateQueries({ queryKey: ["batch-jobs"] });
    } catch (err: unknown) {
      setSubmitError(resolveErrorMessage(err, "batch.uploadError"));
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleRemoveUploadedItem = (assetId: string) => {
    setUploadedItems((prev) => {
      for (const entry of prev) {
        if (entry.assetId === assetId) {
          URL.revokeObjectURL(entry.previewUrl);
          createdUrlsRef.current.delete(entry.previewUrl);
        }
      }
      return prev.filter((entry) => entry.assetId !== assetId);
    });
  };

  const handleClearUploadedItems = () => {
    setUploadedItems((prev) => {
      for (const entry of prev) {
        URL.revokeObjectURL(entry.previewUrl);
        createdUrlsRef.current.delete(entry.previewUrl);
      }
      return [];
    });
  };

  const handleCancelBatch = async () => {
    if (!activeBatchId || isCancelling) return;
    setIsCancelling(true);
    try {
      const res = await cancelBatchJobApiBatchJobsBatchIdCancelPost({
        path: { batch_id: activeBatchId },
      });
      if (res.data) {
        setActiveBatch(res.data as unknown as BatchJobDetailResponse);
        queryClient.invalidateQueries({ queryKey: ["batch-jobs"] });
      }
    } finally {
      setIsCancelling(false);
    }
  };

  const handleExportZip = async (batchId: string) => {
    setIsExporting(true);
    try {
      const response = await fetch(`/api/batch-jobs/${batchId}/export-zip`, {
        credentials: "include",
      });
      if (!response.ok) {
        throw new Error(t("errors.batch.no_outputs"));
      }
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `batch_${batchId}.zip`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => {
        URL.revokeObjectURL(url);
      }, EXPORT_ZIP_REVOKE_DELAY_MS);
    } catch (err: unknown) {
      if (isMountedRef.current) {
        setSubmitError(resolveErrorMessage(err, "errors.batch.no_outputs"));
      }
    } finally {
      if (isMountedRef.current) {
        setIsExporting(false);
      }
    }
  };

  const renderStatusBadge = (status: string) => {
    const label = t(`batch.status.${status}` as never, { defaultValue: status });
    if (status === "succeeded" || status === "completed") {
      return (
        <StatusPill
          tone="success"
          icon={<CheckCircle2 className="h-3 w-3" />}
          className="text-[11px]"
        >
          {label}
        </StatusPill>
      );
    }
    if (status === "failed" || status === "partial_failed") {
      return (
        <StatusPill
          tone="danger"
          icon={<AlertCircle className="h-3 w-3" />}
          className="text-[11px]"
        >
          {label}
        </StatusPill>
      );
    }
    if (status === "running") {
      return (
        <StatusPill
          tone="info"
          icon={<Loader2 className="h-3 w-3 animate-spin" />}
          className="text-[11px]"
        >
          {label}
        </StatusPill>
      );
    }
    if (status === "cancelled") {
      return (
        <StatusPill tone="neutral" icon={<XCircle className="h-3 w-3" />} className="text-[11px]">
          {label}
        </StatusPill>
      );
    }
    return (
      <StatusPill tone="neutral" className="text-[11px]">
        {label}
      </StatusPill>
    );
  };

  return (
    <div className="min-h-screen w-screen bg-[var(--color-canvas-bg)] text-[var(--color-text-primary)]">
      <StudioPageHeader
        backLabel={t("batch.backToWorkspace")}
        icon={<Layers className="h-4 w-4 text-[var(--color-accent-blue)]" />}
        title={t("batch.title")}
      />

      <main className="mx-auto max-w-7xl space-y-8 px-8 py-8">
        <p className="text-sm text-[var(--color-text-secondary)]">{t("batch.subtitle")}</p>

        <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
          {/* Left: Upload + Pipeline Builder */}
          <div className="space-y-6 lg:col-span-7">
            <BatchUploadSection
              items={uploadedItems}
              isUploading={isUploading}
              uploadError={uploadError}
              fileInputRef={fileInputRef}
              onFilesSelected={(files) => void handleFilesSelected(files)}
              onRemoveItem={handleRemoveUploadedItem}
              onClearAll={handleClearUploadedItems}
            />

            <BatchPipelineConfigSection
              isZh={isZh}
              marketingTemplates={marketingTemplates}
              selectedTemplateId={selectedTemplateId}
              brandKits={brandKits}
              selectedBrandKitId={selectedBrandKitId}
              applyBrandLogo={applyBrandLogo}
              jobTitle={jobTitle}
              steps={steps}
              submitError={submitError}
              canStart={uploadedItems.length > 0 && !isUploading}
              isSubmitting={isSubmitting}
              onSelectTemplate={(chosen) => {
                if (chosen) {
                  applyTemplateToPipeline(chosen);
                } else {
                  setSelectedTemplateId("");
                }
              }}
              onSelectBrandKit={(nextId) => {
                setSelectedBrandKitId(nextId);
                if (!nextId) setApplyBrandLogo(false);
              }}
              onToggleApplyBrandLogo={setApplyBrandLogo}
              onOpenBrandKitManager={() => setIsBrandKitModalOpen(true)}
              onJobTitleChange={setJobTitle}
              onAddStep={handleAddStep}
              onRemoveStep={handleRemoveStep}
              onUpdateStep={handleUpdateStep}
              onStartBatch={() => void handleStartBatch()}
            />
          </div>

          {/* Right: Live Progress Monitor + Recent Batches */}
          <BatchProgressPanel
            className="lg:col-span-5"
            activeBatch={activeBatch}
            activeBatchId={activeBatchId}
            recentBatches={recentBatches}
            isCancelling={isCancelling}
            isExporting={isExporting}
            isTerminal={(status) => BATCH_TERMINAL_STATUSES.has(status)}
            renderStatusBadge={renderStatusBadge}
            onCancelBatch={() => void handleCancelBatch()}
            onExportZip={(batchId) => void handleExportZip(batchId)}
            onSelectBatch={setActiveBatchId}
          />
        </div>
      </main>

      <BrandKitManagerModal
        isOpen={isBrandKitModalOpen}
        onClose={() => setIsBrandKitModalOpen(false)}
      />
    </div>
  );
}
