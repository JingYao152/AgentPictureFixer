import { useQuery } from "@tanstack/react-query";
import { getMeApiAuthMeGet } from "../api/generated/sdk.gen";
import type { UserResponse } from "../api/generated/types.gen";

/** Load the authenticated user shared by guards, workspace, and settings. */
export function useCurrentUser() {
  return useQuery<UserResponse | null>({
    queryKey: ["auth", "me"],
    queryFn: async () => {
      const res = await getMeApiAuthMeGet();
      if (res.error) throw res.error;
      return (res.data as unknown as UserResponse) || null;
    },
    retry: false,
    staleTime: 5 * 60 * 1000,
  });
}
