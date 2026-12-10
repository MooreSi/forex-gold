import { useCallback } from "react";
import { api } from "@/api/client";
import { usePoll } from "@/hooks/usePoll";
import { asArray } from "@/lib/asArray";
import type { ParsingState } from "@/api/types";
import type { TeachReply, TeachValues } from "../internal/TeachSignalForm";

export function useParsingController() {
  const state = usePoll<ParsingState>(
    "parsing/state",
    useCallback(() => api.get<ParsingState>("/api/parsing/state"), []),
    10_000,
  );

  const messages = usePoll<{ messages: Record<string, unknown>[]; total: number }>(
    "parsing/messages",
    useCallback(
      () => api.get<{ messages: Record<string, unknown>[]; total: number }>(
        "/api/parsing/messages?limit=100"),
      [],
    ),
    15_000,
  );

  const pending = usePoll<{ pending: Record<string, unknown>[] }>(
    "parsing/unrecognised",
    useCallback(
      () => api.get<{ pending: Record<string, unknown>[] }>("/api/parsing/unrecognised"),
      [],
    ),
    15_000,
  );

  const saveSetting = useCallback(
    async (key: string, value: number) => {
      await api.put("/api/parsing/settings", { [key]: value });
      await state.refresh();
    },
    [state],
  );

  const saveLexicon = useCallback(
    async (category: string, phrases: string[]) => {
      await api.put("/api/parsing/lexicon", { category, phrases });
      await state.refresh();
    },
    [state],
  );

  const setChannelEnabled = useCallback(
    async (channel: string, enabled: boolean) => {
      await api.put("/api/parsing/channel-parser", { channel, enabled });
      await state.refresh();
    },
    [state],
  );

  const dismiss = useCallback(
    async (rowId: number) => {
      await api.post("/api/parsing/unrecognised/resolve", { row_id: rowId, status: "dismissed" });
      await pending.refresh();
    },
    [pending],
  );

  // The server answers {ok: false, error} when the rule cannot be built; the
  // question stays open and the form shows the reason.
  const teach = useCallback(
    async (rowId: number, values: TeachValues): Promise<TeachReply> => {
      const reply = await api.post<TeachReply>("/api/parsing/unrecognised/teach", {
        row_id: rowId, ...values,
      });
      if (reply.ok !== false) await pending.refresh();
      return reply;
    },
    [pending],
  );

  return {
    state,
    messages: asArray<Record<string, unknown>>(messages.data?.messages),
    messageTotal: messages.data?.total ?? 0,
    pending: asArray<Record<string, unknown>>(pending.data?.pending),
    saveSetting, saveLexicon, setChannelEnabled, dismiss, teach,
  };
}
