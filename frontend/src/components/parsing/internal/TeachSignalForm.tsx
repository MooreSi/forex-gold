import { useState } from "react";
import { Button } from "@/components/shared/Button";
import { Tooltip } from "@/components/shared/Tooltip";

export interface TeachValues {
  direction: "BUY" | "SELL";
  entry_low: number;
  entry_high: number | null;
  stop_loss: number;
  tps: number[];
}

export interface TeachReply {
  ok?: boolean;
  error?: string;
}

interface TeachSignalFormProps {
  onTeach: (values: TeachValues) => Promise<TeachReply>;
  onCancel: () => void;
}

const INPUT = "w-full rounded border border-line bg-surface-1 px-2 py-1 text-xs text-ink-1";

const num = (s: string): number | null => {
  const v = Number(s.trim());
  return s.trim() !== "" && Number.isFinite(v) ? v : null;
};

/**
 * What an unread message meant, typed by the operator.
 *
 * The server builds the rule from the message itself and refuses it unless the
 * rule reads these exact values back out, so a typo here comes back as a
 * reason rather than a wrong rule. The message being taught from is not
 * traded: the rule applies to the channel's later messages.
 */
export function TeachSignalForm({ onTeach, onCancel }: TeachSignalFormProps) {
  const [direction, setDirection] = useState<"BUY" | "SELL">("BUY");
  const [low, setLow] = useState("");
  const [high, setHigh] = useState("");
  const [sl, setSl] = useState("");
  const [tps, setTps] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const tpList = tps.split(/[\s,;]+/).map(num).filter((v): v is number => v !== null);
  const ready = num(low) !== null && num(sl) !== null && tpList.length > 0
    && (high.trim() === "" || num(high) !== null);

  const submit = async () => {
    setBusy(true);
    setError(null);
    try {
      const reply = await onTeach({
        direction, entry_low: num(low) as number, entry_high: num(high),
        stop_loss: num(sl) as number, tps: tpList.slice(0, 8),
      });
      if (reply.ok === false) setError(reply.error ?? "The rule could not be saved.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "The rule could not be saved.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mt-2 space-y-2 rounded border border-line bg-surface-1 p-2">
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        <label className="text-[11px] text-ink-3">
          Direction
          <Tooltip label="Which way the message says to trade. The message must contain the word BUY or SELL.">
            <select className={INPUT} value={direction}
              onChange={(e) => setDirection(e.target.value as "BUY" | "SELL")}>
              <option value="BUY">BUY</option>
              <option value="SELL">SELL</option>
            </select>
          </Tooltip>
        </label>
        <label className="text-[11px] text-ink-3">
          Entry from
          <Tooltip label="The first entry price, exactly as the message writes it.">
            <input className={INPUT} inputMode="decimal" value={low}
              onChange={(e) => setLow(e.target.value)} />
          </Tooltip>
        </label>
        <label className="text-[11px] text-ink-3">
          Entry to
          <Tooltip label="The other end of the entry zone. Leave empty when the message gives one entry price.">
            <input className={INPUT} inputMode="decimal" value={high} placeholder="optional"
              onChange={(e) => setHigh(e.target.value)} />
          </Tooltip>
        </label>
        <label className="text-[11px] text-ink-3">
          Stop loss
          <Tooltip label="The stop loss, exactly as the message writes it.">
            <input className={INPUT} inputMode="decimal" value={sl}
              onChange={(e) => setSl(e.target.value)} />
          </Tooltip>
        </label>
      </div>
      <label className="block text-[11px] text-ink-3">
        Take profits
        <Tooltip label="Every take profit in the order the message lists them, separated by commas. Up to eight.">
          <input className={INPUT} value={tps} placeholder="in order, e.g. 3770, 3765, 3760"
            onChange={(e) => setTps(e.target.value)} />
        </Tooltip>
      </label>
      <p className="text-[11px] text-ink-3">
        Copy the numbers exactly as the message shows them. Later messages from this
        channel in the same layout will parse; this one is not traded.
      </p>
      {error && <p className="text-xs text-loss" role="alert">{error}</p>}
      <div className="flex gap-1.5">
        <Button variant="primary" disabled={!ready || busy} onClick={() => void submit()}>
          Teach the parser
        </Button>
        <Button variant="ghost" disabled={busy} onClick={onCancel}>Cancel</Button>
      </div>
    </div>
  );
}
