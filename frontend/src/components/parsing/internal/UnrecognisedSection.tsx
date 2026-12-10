import { useState } from "react";
import { Button } from "@/components/shared/Button";
import { EmptyState } from "@/components/shared/EmptyState";
import { TeachSignalForm, type TeachReply, type TeachValues } from "./TeachSignalForm";

interface UnrecognisedSectionProps {
  pending: Record<string, unknown>[];
  onDismiss: (rowId: number) => Promise<void>;
  onTeach: (rowId: number, values: TeachValues) => Promise<TeachReply>;
}

/**
 * Messages the parser could not read, and the one place an operator teaches it.
 *
 * "A new signal" opens a form for what the message meant; the server builds a
 * rule for that message's channel from the message itself and saves it only if
 * it reads those values back. "Not a signal" dismisses without saving a rule --
 * teaching the parser from a message somebody explicitly said was not a signal
 * is how a channel's chatter starts opening trades.
 *
 * There is no "close everything" or "breakeven" answer here. Until 2026-12-10
 * there were buttons for both, posting to a route that failed on every click;
 * and nothing in the scan reads a learned close or breakeven rule. Those
 * instructions are phrases on the Trigger phrases tab, and the hint says so.
 */
export function UnrecognisedSection({ pending, onDismiss, onTeach }: UnrecognisedSectionProps) {
  const [busy, setBusy] = useState<number | null>(null);
  const [teaching, setTeaching] = useState<number | null>(null);

  if (pending.length === 0) {
    return (
      <EmptyState
        title="Nothing waiting"
        hint="Messages the parser cannot read appear here so you can tell it what they were."
      />
    );
  }

  const dismiss = async (id: number) => {
    setBusy(id);
    try {
      await onDismiss(id);
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="space-y-2">
      <p className="text-[11px] text-ink-3">
        A close-all or move-to-breakeven instruction is taught by adding its wording on
        the Trigger phrases tab.
      </p>
      <ul className="space-y-2">
        {pending.map((row, i) => {
          const id = Number(row["id"]);
          return (
            <li
              key={String(row["id"] ?? i)}
              data-testid={`unrecognised-${String(row["id"] ?? i)}`}
              className="rounded border border-line bg-surface-2 px-3 py-2"
            >
              <p className="text-[11px] text-ink-3">
                {String(row["channel_name"] ?? row["channel"] ?? "—")}
              </p>
              <p className="whitespace-pre-wrap text-xs text-ink-1">
                {String(row["raw_text"] ?? "")}
              </p>
              {teaching === id ? (
                <TeachSignalForm
                  onTeach={(values) => onTeach(id, values)}
                  onCancel={() => setTeaching(null)}
                />
              ) : (
                <div className="mt-2 flex flex-wrap gap-1.5">
                  <Button variant="primary" disabled={busy === id}
                    onClick={() => setTeaching(id)}>
                    A new signal
                  </Button>
                  <Button variant="ghost" disabled={busy === id}
                    onClick={() => void dismiss(id)}>
                    Not a signal
                  </Button>
                </div>
              )}
            </li>
          );
        })}
      </ul>
    </div>
  );
}
