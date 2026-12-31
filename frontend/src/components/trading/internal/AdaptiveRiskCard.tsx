import { EmptyState } from "@/components/shared/EmptyState";
import { asArray } from "@/lib/asArray";
import { cn } from "@/lib/cn";
import { useAdaptiveRisk, type AdaptiveBoard, type AdaptiveBook } from "../hooks/useAdaptiveRisk";

const TIER: Record<AdaptiveBook["tier"], { label: string; tone: string }> = {
  proven: { label: "Proven", tone: "text-profit" },
  unproven: { label: "Unproven", tone: "text-ink-2" },
  failing: { label: "Failing", tone: "text-loss" },
};

/** R always carries its sign, so +12.0R cannot read as 12.0R. */
function signedR(value: number | null | undefined, dp = 1): string {
  if (value == null || !Number.isFinite(value)) return "—";
  return `${value < 0 ? "-" : "+"}${Math.abs(value).toFixed(dp)}R`;
}

function ratio(value: number | null | undefined): string {
  return value == null || !Number.isFinite(value) ? "—" : value.toFixed(2);
}

function tone(value: number): string {
  return value > 0 ? "text-profit" : value < 0 ? "text-loss" : "text-ink-2";
}

function longDate(iso: string | undefined): string {
  if (!iso) return "";
  return new Date(`${iso}T00:00:00Z`).toLocaleDateString("en-GB", {
    day: "numeric", month: "short", year: "numeric", timeZone: "UTC",
  });
}

function Verdict({ board }: { board: AdaptiveBoard }) {
  const text = board.verdict === "pass" ? "Passes"
    : board.verdict === "fail" ? "Does not pass"
      : `Not enough trades yet (${board.n.toLocaleString("en-GB")} of ${board.min_scored})`;
  return (
    <span data-testid="verdict" className={cn("font-semibold",
      board.verdict === "pass" ? "text-profit" : board.verdict === "fail" ? "text-loss" : "text-ink-2")}>
      {text}
    </span>
  );
}

function Board({ id, title, board }: { id: string; title: string; board: AdaptiveBoard }) {
  const scored = board.verdict !== "insufficient";
  return (
    <div data-testid={`adaptive-board-${id}`} className="rounded border border-line p-2">
      <div className="mb-1 flex flex-wrap items-baseline justify-between gap-2 text-[11px]">
        <span className="font-semibold text-ink-1">{title}</span>
        <span className="text-ink-3">{board.n.toLocaleString("en-GB")} trades · <Verdict board={board} /></span>
      </div>
      {scored && (
        <dl className="num grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 text-[11px]">
          <dt className="text-ink-3">As traded</dt>
          <dd data-testid="as-traded" className={tone(board.as_traded_r)}>
            {signedR(board.as_traded_r)} <span className="text-ink-3">profit factor {ratio(board.pf_as_traded)}</span>
          </dd>
          <dt className="text-ink-3">Under the rule</dt>
          <dd data-testid="under-rule" className={tone(board.allocator_r)}>
            {signedR(board.allocator_r)} <span className="text-ink-3">profit factor {ratio(board.pf_allocator)}</span>
          </dd>
          <dt className="text-ink-3">From trading smaller</dt>
          <dd data-testid="size-only" className="text-ink-2">
            {signedR(board.size_only_r)} <span className="text-ink-3">not skill: Max lot size does the same</span>
          </dd>
          <dt className="text-ink-3">From choosing where to cut</dt>
          <dd data-testid="skill" className={tone(board.skill_r)}>
            {signedR(board.skill_r)}{" "}
            <span className="text-ink-3">
              likely range {signedR(board.skill_ci[0])} to {signedR(board.skill_ci[1])}; first
              half {signedR(board.halves[0])}, then {signedR(board.halves[1])}
            </span>
          </dd>
        </dl>
      )}
    </div>
  );
}

function Report({ acting: switched }: { acting?: boolean }) {
  const poll = useAdaptiveRisk();
  const data = poll.data;

  if (!data) {
    return <EmptyState title={poll.error ? "Could not read the adaptive-risk report" : "Reading the trade history"}
      hint={poll.error?.message} />;
  }
  if (data.note) {
    return <EmptyState title="Nothing to score yet" hint={data.note} />;
  }
  if (!data.enabled || !data.history || !data.forward) return null;

  const books = asArray<AdaptiveBook>(data.books);
  const acting = switched ?? Boolean(data.acting);
  const p = data.policy;

  return (
    <div data-testid="adaptive-risk" className="space-y-2">
      {acting ? (
        <p data-testid="adaptive-state"
          className="rounded border border-warning/40 bg-warning/10 px-2 py-1.5 text-[11px] text-ink-1">
          Sizing trades. Each new automated trade is cut to the size shown for its source and
          strategy. It never sizes up and never goes under 0.01. A lot you type, instant market
          entry and a template that sets its own lots are left alone.
        </p>
      ) : (
        <p data-testid="adaptive-state"
          className="rounded border border-line bg-surface-2 px-2 py-1.5 text-[11px] text-ink-2">
          Observe only. No lot size changes. This shows the size each source and strategy would
          have earned on its own record, and what sizing that way would have been worth.
        </p>
      )}

      <table className="w-full text-[11px]">
        <thead>
          <tr className="text-left text-[10px] uppercase tracking-wide text-ink-3">
            <th className="py-1 font-medium">Source</th>
            <th className="py-1 font-medium">Strategy</th>
            <th className="py-1 font-medium">Trades</th>
            <th className="py-1 font-medium">Average</th>
            <th className="py-1 font-medium">Record</th>
            <th className="py-1 font-medium">{acting ? "Trades at" : "Would trade at"}</th>
          </tr>
        </thead>
        <tbody className="num">
          {books.map((b) => (
            <tr key={`${b.source}|${b.strategy}`} data-testid={`adaptive-book-${b.source}|${b.strategy}`}
              className="border-t border-line">
              <td className="py-1 text-ink-1">{b.source || "Unattributed"}</td>
              <td className="py-1 text-ink-2">{b.strategy || "—"}</td>
              <td className="py-1 text-ink-2">{b.trades.toLocaleString("en-GB")}</td>
              <td className={cn("py-1", tone(b.mean_r ?? 0))}>{signedR(b.mean_r, 3)}</td>
              <td className={cn("py-1", TIER[b.tier]?.tone)}>{TIER[b.tier]?.label ?? b.tier}</td>
              <td className="py-1 text-ink-1">×{b.multiplier.toFixed(2)}</td>
            </tr>
          ))}
        </tbody>
      </table>

      <div className="grid gap-2 lg:grid-cols-2">
        <Board id="forward" title={`Unseen trades, since ${longDate(data.frozen_on)}`} board={data.forward} />
        <Board id="history" title="All history in the last year" board={data.history} />
      </div>

      {p && (
        <p className="text-[11px] leading-relaxed text-ink-3">
          The rule, fixed on {longDate(data.frozen_on)} before it was scored: from a book's
          newest {p.window} closed trades, ×{p.proven.toFixed(2)} when the average is clearly above
          zero, ×{p.failing.toFixed(2)} when clearly below, ×{p.unproven.toFixed(2)} otherwise or
          with fewer than {p.min_trades} trades. It never sizes up. It passes only if choosing
          where to cut beats cutting everything equally, with the likely range above zero and both
          halves positive. The history above was seen when the rule was written; only the unseen
          trades can prove it.
          {data.unscored ? ` ${data.unscored} trades with no recorded risk are left out.` : ""}
        </p>
      )}
    </div>
  );
}

/**
 * Adaptive risk, observe only (docs/todo/032).
 *
 * A desk gives a book size in proportion to its record. This shows what that
 * would look like here, book by book, and scores the idea honestly: what
 * trading smaller saved is kept apart from what choosing saved, because any
 * rule that cuts size "beats" a losing book.
 *
 * Nothing on this card is a control and nothing it shows changes an order.
 * Off, it draws nothing and makes no request.
 */
/**
 * `acting` is the sizing switch as the Risk page holds it. Given, it decides
 * the wording: the report is polled every five minutes and would otherwise
 * go on saying "Observe only" after the switch went on. Left out, the
 * report's own word is used.
 */
export function AdaptiveRiskCard({ on, acting }: { on: boolean; acting?: boolean }) {
  if (!on) return null;
  return <Report acting={acting} />;
}
