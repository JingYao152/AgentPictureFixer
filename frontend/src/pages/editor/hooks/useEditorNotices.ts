import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import type { EditorToastTone } from "../../../features/canvas/EditorToastBanner";

const NOTICE_AUTO_DISMISS_MS = 4500;

export interface EditorNotice {
  id: number;
  text: string;
  tone: EditorToastTone;
}

export interface UseEditorNoticesOptions {
  addRasterLayer: (input: { assetId: string; name: string }) => string;
}

export interface UseEditorNoticesResult {
  notice: EditorNotice | null;
  recoverableAssetIds: string[];
  showNotice: (text: string, tone?: EditorToastTone) => void;
  dismissNotice: () => void;
  setRecoverableAssetIds: (ids: string[]) => void;
  handleMountRecoveredAssets: () => void;
}

export function useEditorNotices({
  addRasterLayer,
}: Readonly<UseEditorNoticesOptions>): UseEditorNoticesResult {
  const { t } = useTranslation();
  const noticeSeqRef = useRef(0);
  const [notice, setNotice] = useState<EditorNotice | null>(null);
  const [recoverableAssetIds, setRecoverableAssetIds] = useState<string[]>([]);

  const showNotice = useCallback((text: string, tone: EditorToastTone = "status") => {
    if (!text) {
      setNotice(null);
      return;
    }
    setNotice({ id: ++noticeSeqRef.current, text, tone });
  }, []);

  const dismissNotice = useCallback(() => {
    setNotice(null);
  }, []);

  useEffect(() => {
    if (!notice || notice.tone === "error") return;
    const timer = window.setTimeout(() => {
      setNotice((prev) => (prev?.id === notice.id ? null : prev));
    }, NOTICE_AUTO_DISMISS_MS);
    return () => window.clearTimeout(timer);
  }, [notice]);

  const handleMountRecoveredAssets = useCallback(() => {
    if (recoverableAssetIds.length === 0) return;
    for (const assetId of recoverableAssetIds) {
      addRasterLayer({ assetId, name: t("editor.recoveredResultLayer") });
    }
    setRecoverableAssetIds([]);
    showNotice(t("editor.recoveredResultAdded"), "status");
  }, [addRasterLayer, recoverableAssetIds, showNotice, t]);

  return {
    notice,
    recoverableAssetIds,
    showNotice,
    dismissNotice,
    setRecoverableAssetIds,
    handleMountRecoveredAssets,
  };
}
