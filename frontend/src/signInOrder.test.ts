import { QueryClient, QueryObserver, focusManager, onlineManager } from "@tanstack/react-query";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { fetchApi, fetchMe } from "./api";
import { setSessionUser, watchSession } from "./session";

// Everything that can happen to the check of who is signed in, in random orders (#148). One rule:
// after a failed check no change is sent until a check answered, or someone signed in here, and
// then none is held back.

type Person = "ann" | "bob" | null;
interface Check { person: Person; limited: boolean; end: (status: number, person?: Person) => void }
interface Change { name: string; session: number; state: "waits" | "sent" | "refused" | "gone"; answer: () => void }

const KEY = ["auth-me"];
const me = (person: Person) => person && { id: person === "ann" ? 1 : 2, name: person, topic: "" };
const reply = (status: number, body: unknown) => ({ ok: status < 400, status, text: async () => JSON.stringify(body) });

/** The same numbers for the same seed. */
function randomFrom(seed: number) {
  return () => {
    seed = (seed + 0x6d2b79f5) | 0;
    let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** Lets everything that is due happen. Nothing here waits for a timer. */
const settle = async () => { for (let i = 0; i < 60; i++) await Promise.resolve(); };

let limits: AbortController[] = [];
let stop = () => {};

beforeEach(() => {
  vi.spyOn(AbortSignal, "timeout").mockImplementation(() => {
    const limit = new AbortController();
    limits.push(limit);
    return limit.signal;
  });
});

afterEach(() => {
  stop();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  focusManager.setFocused(undefined);
  onlineManager.setOnline(true);
});

async function run(seed: number, steps: number, seen: Map<string, number>) {
  const count = (what: string) => seen.set(what, (seen.get(what) ?? 0) + 1);
  const random = randomFrom(seed);
  const pick = <T,>(list: T[]): T => list[Math.floor(random() * list.length)];
  const log: string[] = [];
  let problem = "";
  const fail = (what: string) => { problem ||= what; };

  // What is true: who the cookie belongs to, and what this tab was told about it.
  let cookie: Person = "ann";
  let person: Person | undefined;
  let session = 0;
  let known = false;
  let newest: Check | null = null;
  const checks: Check[] = [];
  const changes: Change[] = [];
  const learn = (next: Person) => {
    if (person !== undefined && person !== next) session += 1;
    person = next;
    known = true;
  };

  vi.stubGlobal("fetch", (path: string, init: RequestInit = {}) => new Promise((resolve, reject) => {
    if (path !== "/api/v1/auth/me") {
      const change = changes[Number(path)];
      if (!known) fail(`${path} was sent while nobody knows who is signed in`);
      if (change.session !== session) fail(`${path} was sent for someone else`);
      if (changes.some((other) => other.state === "waits" && Number(other.name) < Number(path))) fail(`${path} was sent before an older one`);
      change.state = "sent";
      change.answer = () => resolve(reply(200, {}));
      return;
    }
    const check: Check = {
      person: cookie,
      limited: init.signal != null,
      end: (status, answer = check.person) => {
        checks.splice(checks.indexOf(check), 1);
        if (check === newest) {
          newest = null;
          if (status === 200 || status === 401) learn(answer);
          else known = false;
        }
        if (status === 0) reject(new TypeError("Failed to fetch"));
        else resolve(reply(status, status === 200 ? me(answer) : { detail: `${status}` }));
      },
    };
    if (check.limited !== (!known && person !== undefined)) fail(`a check with${check.limited ? "" : "out"} a limit`);
    init.signal?.addEventListener("abort", () => {
      if (checks.includes(check)) checks.splice(checks.indexOf(check), 1);
      if (check === newest) { newest = null; known = false; }
      reject(init.signal?.reason);
    });
    newest = check;
    checks.push(check);
  }));

  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  client.mount();
  let unwatch = watchSession(client);
  const observer = new QueryObserver(client, { queryKey: KEY, queryFn: fetchMe });
  const leave = observer.subscribe(() => {});
  stop = () => { leave(); unwatch(); client.unmount(); client.clear(); limits = []; };

  const again = () => {
    // A newer check replaces the running one, except the very first.
    if (person !== undefined) newest = null;
    void client.invalidateQueries({ queryKey: KEY });
  };
  const byHand = () => {
    const topic = `${random()}`;
    client.setQueryData(KEY, (old: object | null | undefined) => old && { ...old, topic });
    if (person && client.getQueryData<{ topic: string }>(KEY)?.topic !== topic) fail("what was saved is not shown");
  };
  const press = () => {
    const change: Change = { name: `${changes.length}`, session, state: "waits", answer: () => {} };
    changes.push(change);
    // A waiting change starts a new check, which replaces the running one.
    if (!known) newest = null;
    fetchApi(change.name, { method: "PUT", body: "{}" }).then(
      () => {
        // Like a saved topic: written by hand, and then the server is asked.
        byHand();
        if (random() < 0.5) again();
      },
      (err: Error & { status?: number }) => {
        if (err.name === "StaleSessionError") {
          if (change.session === session) fail(`${change.name} was dropped, but it is still the same person`);
          if (change.state === "waits") change.state = "gone";
        } else if (err.status === 412) {
          if (known) fail(`${change.name} was refused, but it is known who is signed in`);
          change.state = "refused";
        } else throw err;
      },
    );
  };

  const events: Record<string, () => unknown> = {
    "return to the tab": () => { focusManager.setFocused(false); focusManager.setFocused(true); },
    "ask again": again,
    "a check answers": () => {
      const check = pick(checks);
      // The server may have looked at the cookie when it was asked, or only now.
      const answer = random() < 0.5 ? check?.person : cookie;
      check?.end(answer === null ? 401 : 200, answer);
    },
    "a check fails": () => {
      if (!newest) again();
      pick(checks)?.end(pick([0, 500, 503, 403]));
    },
    "the check is cancelled": () => {
      if (person === undefined) return;
      newest = null;
      return client.cancelQueries({ queryKey: KEY });
    },
    "watched anew": () => { unwatch(); unwatch = watchSession(client); },
    "the time is up": () => { for (const limit of limits.splice(0)) limit.abort(new DOMException("Too late", "TimeoutError")); },
    "someone signs in elsewhere": () => { cookie = pick<Person>(["ann", "bob", null]); },
    "written by hand": byHand,
    "press": () => { if (person) press(); },
    "press twice": () => { if (person) { press(); press(); } },
    "a change is answered": () => pick(changes.filter(({ state }) => state === "sent"))?.answer(),
    "offline or online": () => onlineManager.setOnline(!onlineManager.isOnline()),
    "sign in or out here": () => {
      if (person === undefined) return;
      cookie = person === null ? pick<Person>(["ann", "bob"]) : null;
      newest = null;
      const next = cookie;
      // What the app does with the answer to signing in or out.
      const done = setSessionUser(client, me(next));
      learn(next);
      return done;
    },
  };

  for (let step = 0; step < steps; step++) {
    const name = pick(Object.keys(events));
    const before: boolean = known;
    const waited = changes.some(({ state }) => state === "waits");
    count(waited ? `${name}, while a change waits` : name);
    await events[name]();
    await settle();
    log.push(`${name}: ${person} ${known ? "known" : "not known"}, cookie ${cookie}, ${changes.map(({ state }) => state).join(" ")}`);
    if (before !== known) count(known ? "known again" : "not known");
    if (known && changes.some(({ state }) => state === "waits")) fail("a change is held back");
    // The bar and the changes go by the same thing.
    const { isError, error } = observer.getCurrentResult();
    if (person !== undefined && (isError === known || (error !== null) === known)) fail("the bar is wrong");
    if (problem) throw new Error(`Seed ${seed}: ${problem}\n${log.join("\n")}`);
  }
  onlineManager.setOnline(true);
  for (let i = 0; i < 3; i++) { await settle(); events["the time is up"](); }
  await settle();
  if (problem || changes.some(({ state }) => state === "waits")) throw new Error(`Seed ${seed}: ${problem || "a change waits for ever"}`);
  for (const { state } of changes) count(state);
  stop();
  return Object.keys(events);
}

it("sends a change only for someone who is known, and holds none back then, in any order of events", async () => {
  const seen = new Map<string, number>();
  let events: string[] = [];
  for (let seed = 1; seed <= 2000; seed++) events = await run(seed, 60, seen);
  // It did come to all of this.
  const cases = ["not known", "known again", "sent", "refused", "gone", ...events.map((name) => `${name}, while a change waits`)];
  expect(cases.filter((what) => (seen.get(what) ?? 0) < 100)).toEqual([]);
});
