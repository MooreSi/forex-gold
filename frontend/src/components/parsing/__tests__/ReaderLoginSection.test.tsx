import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ReaderLoginSection } from "../internal/ReaderLoginSection";

/**
 * bugs/074: the React port dropped the Telegram login wizard, so the setup
 * guide's "click Authenticate" pointed at nothing and an install with no
 * session could never add a channel. These pin each step of the replacement.
 */

type Call = { url: string; method: string; body: unknown };
let calls: Call[];
let answers: Record<string, { status: number; body: unknown }>;

beforeEach(() => {
  calls = [];
  answers = {};
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    calls.push({ url, method, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    const a = answers[url] ?? { status: 200, body: { ok: true } };
    return {
      ok: a.status < 400, status: a.status, statusText: "",
      json: async () => a.body,
    };
  }));
});
afterEach(() => vi.unstubAllGlobals());

const posts = () => calls.filter((c) => c.method === "POST");

describe("ReaderLoginSection", () => {
  it("offers to send a login code when the reader is disconnected", async () => {
    const onChanged = vi.fn();
    render(<ReaderLoginSection reader={{ auth_state: "disconnected" }} onChanged={onChanged} />);

    await userEvent.click(screen.getByRole("button", { name: /send login code/i }));

    await waitFor(() => expect(onChanged).toHaveBeenCalled());
    expect(posts().map((c) => c.url)).toEqual(["/api/parsing/reader/send-code"]);
  });

  it("offers the same first step after a failed login, and shows why it failed", () => {
    render(
      <ReaderLoginSection
        reader={{ auth_state: "failed", auth_error: "Invalid API ID or API Hash" }}
        onChanged={vi.fn()}
      />,
    );

    expect(screen.getByRole("button", { name: /send login code/i })).toBeInTheDocument();
    expect(screen.getByText("Invalid API ID or API Hash")).toBeInTheDocument();
  });

  it("shows the backend's refusal in its own words", async () => {
    answers["/api/parsing/reader/send-code"] = {
      status: 409,
      body: { error: { kind: "refusal", message: "Save your phone number in Settings first.", ref: null } },
    };
    render(<ReaderLoginSection reader={{ auth_state: "disconnected" }} onChanged={vi.fn()} />);

    await userEvent.click(screen.getByRole("button", { name: /send login code/i }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Save your phone number in Settings first.");
  });

  it("asks for the code once Telegram has sent it, and submits what was typed", async () => {
    const onChanged = vi.fn();
    render(<ReaderLoginSection reader={{ auth_state: "awaiting_code" }} onChanged={onChanged} />);

    await userEvent.type(screen.getByLabelText(/login code/i), "24680");
    await userEvent.click(screen.getByRole("button", { name: /verify code/i }));

    await waitFor(() => expect(onChanged).toHaveBeenCalled());
    expect(posts()).toEqual([
      { url: "/api/parsing/reader/verify-code", method: "POST", body: { code: "24680" } },
    ]);
  });

  it("asks for the two-step password when the account has one", async () => {
    render(<ReaderLoginSection reader={{ auth_state: "awaiting_2fa" }} onChanged={vi.fn()} />);

    const field = screen.getByLabelText(/password/i);
    expect(field).toHaveAttribute("type", "password");
    await userEvent.type(field, "s3cret");
    await userEvent.click(screen.getByRole("button", { name: /verify password/i }));

    await waitFor(() => expect(posts()).toHaveLength(1));
    expect(posts()[0]).toEqual(
      { url: "/api/parsing/reader/verify-2fa", method: "POST", body: { password: "s3cret" } },
    );
  });

  it("once connected, loads the groups and assigns the chosen one to a slot", async () => {
    answers["/api/parsing/reader/groups"] = {
      status: 200,
      body: { groups: [
        { id: -1001, name: "Gold VIP", type: "channel", unread_count: 0 },
        { id: -1002, name: "Scalp Room", type: "supergroup", unread_count: 2 },
      ] },
    };
    const onChanged = vi.fn();
    render(<ReaderLoginSection reader={{ auth_state: "connected" }} onChanged={onChanged} />);

    await userEvent.click(screen.getByRole("button", { name: /load groups/i }));
    await userEvent.selectOptions(await screen.findByLabelText(/^group$/i), "-1002");
    await userEvent.selectOptions(screen.getByLabelText(/^slot$/i), "2");
    await userEvent.click(screen.getByRole("button", { name: /assign/i }));

    await waitFor(() => expect(onChanged).toHaveBeenCalled());
    expect(posts()).toEqual([
      { url: "/api/parsing/reader/assign", method: "POST",
        body: { slot: 2, group_id: -1002, group_name: "Scalp Room" } },
    ]);
  });

  it("says so when the account has no groups to offer", async () => {
    answers["/api/parsing/reader/groups"] = { status: 200, body: { groups: [] } };
    render(<ReaderLoginSection reader={{ auth_state: "connected" }} onChanged={vi.fn()} />);

    await userEvent.click(screen.getByRole("button", { name: /load groups/i }));

    expect(await screen.findByText(/no groups or channels found/i)).toBeInTheDocument();
  });

  it("shows which channel each slot is reading", () => {
    render(
      <ReaderLoginSection
        reader={{ auth_state: "connected", slots: [
          { slot: 1, group_name: "Gold VIP", listener_active: true },
          { slot: 2, group_name: null, listener_active: false },
        ] }}
        onChanged={vi.fn()}
      />,
    );

    expect(screen.getByText(/slot 1: gold vip/i)).toBeInTheDocument();
    expect(screen.getByText(/slot 2: empty/i)).toBeInTheDocument();
  });

  it("disconnects without asking, but asks before deleting the session", async () => {
    const confirm = vi.fn(() => false);
    vi.stubGlobal("confirm", confirm);
    render(<ReaderLoginSection reader={{ auth_state: "connected" }} onChanged={vi.fn()} />);

    await userEvent.click(screen.getByRole("button", { name: /reset session/i }));
    expect(confirm).toHaveBeenCalled();
    expect(posts()).toEqual([]);

    await userEvent.click(screen.getByRole("button", { name: /^disconnect$/i }));
    await waitFor(() => expect(posts().map((c) => c.url)).toEqual(["/api/parsing/reader/disconnect"]));
  });
});
