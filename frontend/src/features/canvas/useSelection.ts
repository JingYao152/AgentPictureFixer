import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  clearSelectionApiSessionsSessionIdSelectionDelete,
  commitSelectionApiSessionsSessionIdSelectionPost,
  readSelectionApiSessionsSessionIdSelectionGet,
  redoSelectionApiSessionsSessionIdSelectionRedoPost,
  refineSelectionApiSessionsSessionIdSelectionRefinePost,
  undoSelectionApiSessionsSessionIdSelectionUndoPost,
} from "../../api/generated/sdk.gen";
import type { SelectionResponse } from "../../api/generated/types.gen";

const selectionKey = (sessionId: string | null, revisionId: string | null) =>
  ["selection", sessionId, revisionId] as const;

/** Server state for the active selection and its undo/redo stack. */
export function useSelection(sessionId: string | null, revisionId: string | null) {
  const queryClient = useQueryClient();

  const query = useQuery({
    queryKey: selectionKey(sessionId, revisionId),
    queryFn: async () => {
      const res = await readSelectionApiSessionsSessionIdSelectionGet({
        path: { session_id: sessionId ?? "" },
        throwOnError: true as const,
      });
      return res.data as unknown as SelectionResponse;
    },
    enabled: Boolean(sessionId && revisionId),
  });

  const store = (data: SelectionResponse) => {
    queryClient.setQueryData(selectionKey(sessionId, revisionId), data);
  };

  const commit = useMutation({
    mutationFn: async (file: File) => {
      const res = await commitSelectionApiSessionsSessionIdSelectionPost({
        path: { session_id: sessionId ?? "" },
        body: { file: file as unknown as string },
        throwOnError: true as const,
      });
      return res.data as unknown as SelectionResponse;
    },
    onSuccess: store,
  });

  const refine = useMutation({
    mutationFn: async ({
      file,
      baseMaskAssetId,
    }: {
      file: File;
      baseMaskAssetId?: string | null;
    }) => {
      const res = await refineSelectionApiSessionsSessionIdSelectionRefinePost({
        path: { session_id: sessionId ?? "" },
        body: {
          file: file as unknown as string,
          base_mask_asset_id: baseMaskAssetId ?? undefined,
        },
        throwOnError: true as const,
      });
      return res.data as unknown as SelectionResponse;
    },
    onSuccess: store,
  });

  const undo = useMutation({
    mutationFn: async () => {
      const res = await undoSelectionApiSessionsSessionIdSelectionUndoPost({
        path: { session_id: sessionId ?? "" },
        throwOnError: true as const,
      });
      return res.data as unknown as SelectionResponse;
    },
    onSuccess: store,
  });

  const redo = useMutation({
    mutationFn: async () => {
      const res = await redoSelectionApiSessionsSessionIdSelectionRedoPost({
        path: { session_id: sessionId ?? "" },
        throwOnError: true as const,
      });
      return res.data as unknown as SelectionResponse;
    },
    onSuccess: store,
  });

  const clear = useMutation({
    mutationFn: async () => {
      const res = await clearSelectionApiSessionsSessionIdSelectionDelete({
        path: { session_id: sessionId ?? "" },
        throwOnError: true as const,
      });
      return res.data as unknown as SelectionResponse;
    },
    onSuccess: store,
  });

  return {
    selection: query.data,
    isLoading: query.isLoading,
    commit,
    refine,
    undo,
    redo,
    clear,
  };
}

export default useSelection;
