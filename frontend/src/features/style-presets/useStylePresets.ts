import { type UseQueryResult, useQuery } from "@tanstack/react-query";
import { listStylePresetsApiStylePresetsGet } from "../../api/generated/sdk.gen";
import type { StylePresetCatalogResponse } from "../../api/generated/types.gen";

export const STYLE_PRESETS_QUERY_KEY = ["style-presets"] as const;

/** Shared TanStack Query hook for built-in style presets (reused by Inspector and Command Palette). */
export function useStylePresets(): UseQueryResult<StylePresetCatalogResponse> {
  return useQuery<StylePresetCatalogResponse>({
    queryKey: STYLE_PRESETS_QUERY_KEY,
    queryFn: async () => {
      const res = await listStylePresetsApiStylePresetsGet({
        throwOnError: true as const,
      });
      return (
        (res.data as unknown as StylePresetCatalogResponse | undefined) ?? {
          presets: [],
        }
      );
    },
    retry: 1,
    staleTime: 300_000,
  });
}
