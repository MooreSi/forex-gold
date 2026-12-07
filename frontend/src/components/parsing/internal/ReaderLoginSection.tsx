import { useState, type ReactNode } from "react";
import { api, ApiError } from "@/api/client";
import { Button } from "@/components/shared/Button";
import { Tooltip } from "@/components/shared/Tooltip";
import { asArray } from "@/lib/asArray";
import { cn } from "@/lib/cn";

/**
 * Log the Telegram reader in, and point its slots at channels (bugs/074).
 *
 * The NiceGUI page had this wizard; the React port shipped without it, so the
 * setup guide's "click Authenticate" pointed at nothing and an install with no
 * Telethon session could never add a channel. Which step shows follows the
 * reader's `auth_state` from `/api/parsing/state`; after each action the
 * parent re-reads that state (`onChanged`) rather than this card guessing it.
 */

interface ReaderLoginSectionProps {
  reader: Record<string, unknown>;
  onChanged: () => void | Promise<void>;
}

interface Group { id: number; name: string; type: string; unread_count: number }

const SLOTS = [1, 2, 3];
const INPUT = "w-full rounded border border-line bg-surface-1 px-2 py-1 text-xs text-ink-1";

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="flex min-w-0 flex-1 flex-col gap-1 text-[11px] text-ink-3">
      {label}
      {children}
    </label>
  );
}

export function ReaderLoginSection({ reader, onChanged }: ReaderLoginSectionProps) {
  const state = String(reader["auth_state"] ?? "").toLowerCase();
  const authError = reader["auth_error"] ? String(reader["auth_error"]) : "";
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const [code, setCode] = useState("");
  const [password, setPassword] = useState("");
  const [groups, setGroups] = useState<Group[] | null>(null);
  const [groupId, setGroupId] = useState("");
  const [slot, setSlot] = useState(1);

  async function run(action: () => Promise<unknown>, done?: string) {
    setBusy(true);
    setError("");
    setNote("");
    try {
      await action();
      if (done) setNote(done);
      await onChanged();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  async function loadGroups() {
    setBusy(true);
    setError("");
    try {
      const r = await api.get<{ groups: Group[] }>("/api/parsing/reader/groups");
      const list = asArray<Group>(r.groups);
      setGroups(list);
      setGroupId(list.length ? String(list[0].id) : "");
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  function assign() {
    const g = groups?.find((x) => String(x.id) === groupId);
    if (!g) return;
    void run(
      () => api.post("/api/parsing/reader/assign", { slot, group_id: g.id, group_name: g.name }),
      `Slot ${slot} is now reading ${g.name}.`,
    );
  }

  let body: ReactNode;
  if (state === "connected" || state === "reconnecting") {
    const slots = asArray<Record<string, unknown>>(reader["slots"]);
    body = (
      <div className="space-y-2">
        {slots.length > 0 && (
          <ul className="flex flex-wrap gap-x-4 gap-y-1 text-[11px]">
            {slots.map((s) => (
              <li key={String(s["slot"])} className={s["listener_active"] ? "text-profit" : "text-ink-3"}>
                Slot {String(s["slot"])}: {s["group_name"] ? String(s["group_name"]) : "empty"}
              </li>
            ))}
          </ul>
        )}
        <div className="flex flex-wrap items-end gap-2">
          <Button onClick={() => void loadGroups()} disabled={busy}>Load groups</Button>
          {groups && groups.length > 0 && (
            <>
              <Field label="Group">
                <Tooltip label="The Telegram channel or group this slot will read signals from.">
                  <select className={INPUT} value={groupId} onChange={(e) => setGroupId(e.target.value)}>
                    {groups.map((g) => (
                      <option key={g.id} value={String(g.id)}>{g.name} ({g.type})</option>
                    ))}
                  </select>
                </Tooltip>
              </Field>
              <label className="flex flex-col gap-1 text-[11px] text-ink-3">
                Slot
                <Tooltip label="The reader listens to up to three channels at once. Assigning to a slot that is in use replaces its channel.">
                  <select className={INPUT} value={slot} onChange={(e) => setSlot(Number(e.target.value))}>
                    {SLOTS.map((n) => <option key={n} value={n}>{n}</option>)}
                  </select>
                </Tooltip>
              </label>
              <Button variant="success" onClick={assign} disabled={busy}>Assign</Button>
            </>
          )}
          <span className="flex-1" />
          <Button
            variant="ghost"
            disabled={busy}
            onClick={() => void run(() => api.post("/api/parsing/reader/disconnect"), "Disconnected.")}
          >
            Disconnect
          </Button>
          <Button
            variant="danger"
            disabled={busy}
            onClick={() => {
              if (!window.confirm(
                "Log this machine out of Telegram and delete its saved session? You will need a new login code.",
              )) return;
              void run(() => api.post("/api/parsing/reader/reset-session"), "Session deleted.");
            }}
          >
            Reset session
          </Button>
        </div>
        {groups && groups.length === 0 && (
          <p className="text-[11px] text-ink-3">No groups or channels found on this Telegram account.</p>
        )}
      </div>
    );
  } else if (state === "awaiting_code") {
    body = (
      <form
        className="flex flex-wrap items-end gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          void run(() => api.post("/api/parsing/reader/verify-code", { code }));
        }}
      >
        <Field label="Login code (sent to your Telegram app)">
          <Tooltip label="The code arrives as a message from Telegram in your Telegram app, not by SMS.">
            <input className={INPUT} value={code} inputMode="numeric" autoComplete="one-time-code"
              onChange={(e) => setCode(e.target.value)} />
          </Tooltip>
        </Field>
        <Button type="submit" disabled={busy || !code.trim()}>Verify code</Button>
      </form>
    );
  } else if (state === "awaiting_2fa") {
    body = (
      <form
        className="flex flex-wrap items-end gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          void run(() => api.post("/api/parsing/reader/verify-2fa", { password }));
        }}
      >
        <Field label="Two-step verification password">
          <Tooltip label="The cloud password you set in Telegram under Privacy and Security → Two-Step Verification. It is sent to Telegram and not stored.">
            <input className={INPUT} type="password" value={password} autoComplete="current-password"
              onChange={(e) => setPassword(e.target.value)} />
          </Tooltip>
        </Field>
        <Button type="submit" disabled={busy || !password}>Verify password</Button>
      </form>
    );
  } else {
    body = (
      <div className="flex flex-wrap items-center gap-3">
        <Button
          variant="success"
          disabled={busy}
          onClick={() => void run(() => api.post("/api/parsing/reader/send-code"), "Code sent: check your Telegram app.")}
        >
          Send login code
        </Button>
        <span className="text-[11px] text-ink-3">
          Uses the API ID, API hash and phone saved in Settings → Connections → Telegram reader.
        </span>
      </div>
    );
  }

  return (
    <section
      data-testid="reader-login"
      className="mb-3 rounded-md border border-line bg-surface-2 px-3 py-2"
    >
      <h3 className="mb-2 text-[10px] uppercase tracking-wide text-ink-3">
        {state === "connected" || state === "reconnecting" ? "Telegram channels" : "Telegram login"}
      </h3>
      {body}
      {authError && state !== "connected" && (
        <p className="mt-2 text-[11px] text-warning">{authError}</p>
      )}
      {error && (
        <p role="alert" className="mt-2 text-[11px] text-loss">{error}</p>
      )}
      {note && !error && <p className={cn("mt-2 text-[11px] text-profit")}>{note}</p>}
    </section>
  );
}
