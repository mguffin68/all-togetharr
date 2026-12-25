import { useMutation, useQueryClient } from "@tanstack/react-query";
import { fetchApi } from "../api";

export type SetupStateRequest = "checklist" | "done";

export type SetupStateValue = "guide" | "checklist" | "done";

export interface SetupStateResponse {
  state: SetupStateValue;
}

function userKey(value: unknown): string | null {
  if (value == null || typeof value !== "object" || Array.isArray(value)) {
    return null;
  }
  const record = value as Record<string, unknown>;
  if (typeof record.id === "number" || typeof record.id === "string") {
    return `id:${record.id}`;
  }
  if (typeof record.name === "string") {
    return `name:${record.name}`;
  }
  return null;
}

export function useSetupState(options?: {
  onSuccess?: (
    data: SetupStateResponse,
    variables: SetupStateRequest,
  ) => void;
}) {
  const queryClient = useQueryClient();

  return useMutation<
    SetupStateResponse,
    unknown,
    SetupStateRequest,
    { userKey: string | null }
  >({
    mutationFn: async (state) => {
      const data = (await fetchApi("/api/v1/setup", {
        method: "PUT",
        body: JSON.stringify({ state }),
      })) as SetupStateResponse | null | undefined;
      if (data?.state !== "checklist" && data?.state !== "done") {
        throw new Error("Unexpected setup state");
      }
      return data;
    },
    onMutate: () => ({
      userKey: userKey(queryClient.getQueryData(["auth-me"])),
    }),
    onSuccess: (data, variables, onMutateResult) => {
      queryClient.setQueryData(["auth-me"], (old: unknown) => {
        if (old == null || typeof old !== "object" || Array.isArray(old)) {
          return old;
        }
        if (onMutateResult?.userKey !== userKey(old)) {
          return old;
        }
        const next = { ...(old as Record<string, unknown>) };
        if (data.state === "done") {
          delete next.setup_state;
        } else {
          next.setup_state = data.state;
        }
        return next;
      });
      queryClient.resetQueries({ queryKey: ["health-checks"] });
      options?.onSuccess?.(data, variables);
    },
  });
}
