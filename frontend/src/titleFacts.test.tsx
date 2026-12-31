import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import TitleFacts, { formatLength } from "./extras/TitleFacts";
import type { TitleExtrasData } from "./extras/useTitleExtras";
import { fakeApi, json, type Handler } from "./test/fakeApi";

const EMPTY: TitleExtrasData = {
  tagline: null,
  certification: null,
  runtime_minutes: null,
  genres: [],
  score: null,
  people: [],
  trailers: [],
};

const FULL: TitleExtrasData = {
  tagline: "Nobody leaves the tower.",
  certification: { rating: "TV-MA", country: "US" },
  runtime_minutes: 52,
  genres: ["Drama", "Sci-Fi & Fantasy"],
  score: 8.26,
  people: [],
  trailers: [],
};

function renderFacts(
  handler: Handler,
  type: "movie" | "series" = "series",
  tmdbId = 1396,
) {
  const api = fakeApi({
    [`GET /api/v1/discover/title/${type}/${tmdbId}/extras`]: handler,
  });
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const utils = render(
    <QueryClientProvider client={client}>
      <TitleFacts type={type} tmdbId={tmdbId} />
    </QueryClientProvider>,
  );
  return { ...utils, api, client };
}

beforeEach(() => {
  localStorage.clear();
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("formatLength", () => {
  it("formats movie lengths without a zero hours or zero minutes part", () => {
    expect(formatLength(116, "movie")).toBe("1 h 56 min");
    expect(formatLength(45, "movie")).toBe("45 min");
    expect(formatLength(120, "movie")).toBe("2 h");
    expect(formatLength(60, "movie")).toBe("1 h");
  });

  it("adds per episode only for a series", () => {
    expect(formatLength(52, "series")).toBe("52 min per episode");
    expect(formatLength(116, "series")).toBe("1 h 56 min per episode");
    expect(formatLength(120, "series")).toBe("2 h per episode");
    expect(formatLength(52, "movie")).not.toContain("per episode");
  });
});

describe("TitleFacts", () => {
  it("shows rating, length, genres, score and tagline in order, with hidden labels", async () => {
    const { container } = renderFacts(() => json(FULL));

    await waitFor(() => screen.getByText("Nobody leaves the tower."));
    const list = container.querySelector("ul.title-facts");
    expect(list).toBeTruthy();
    const items = Array.from(list!.querySelectorAll("li"));
    expect(items).toHaveLength(4);
    expect(items[0].textContent).toContain("Age rating");
    expect(items[0].textContent).toContain("TV-MA");
    expect(items[0].getAttribute("title")).toBe("Age rating in United States");
    expect(items[1].textContent).toContain("Length");
    expect(items[1].textContent).toContain("52 min per episode");
    expect(items[2].textContent).toContain("Genres");
    expect(items[2].textContent).toContain("Drama, Sci-Fi & Fantasy");
    expect(items[3].textContent).toContain("TMDB 8.3");
    expect(items[3].textContent).toContain("out of 10");
    expect(container.querySelector(".title-tagline")?.textContent).toBe(
      "Nobody leaves the tower.",
    );
    // Tagline comes after the facts list.
    expect(
      container.querySelector(".title-facts")!.compareDocumentPosition(
        container.querySelector(".title-tagline")!,
      ) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
  });

  it("formats a movie length without per episode and a score to one decimal", async () => {
    renderFacts(
      () => json({ ...FULL, runtime_minutes: 116, score: 8.26 }),
      "movie",
      603,
    );
    await waitFor(() => screen.getByText("Nobody leaves the tower."));
    expect(screen.getByText(/TMDB 8\.3/)).toBeTruthy();
    const text = document.body.textContent ?? "";
    expect(text).toContain("1 h 56 min");
    expect(text).not.toContain("per episode");
  });

  it("leaves no gap or stray dot for missing facts, and shows no TMDB score when null", async () => {
    const { container } = renderFacts(() =>
      json({ ...EMPTY, runtime_minutes: 45, genres: ["Drama"] }),
    );

    await waitFor(() => {
      expect(container.querySelector(".title-facts li")?.textContent).toContain(
        "45 min per episode",
      );
    });
    const items = Array.from(container.querySelectorAll(".title-facts li"));
    expect(items).toHaveLength(2);
    expect(items[0].textContent).toContain("45 min per episode");
    expect(items[1].textContent).toContain("Drama");
    const factsText = container.querySelector(".title-facts")?.textContent ?? "";
    expect(factsText).not.toContain("·");
    expect(factsText).not.toContain("TMDB");
    expect(container.querySelector(".title-tagline")).toBeNull();
  });

  it("shows a tagline on its own when there are no facts", async () => {
    const { container } = renderFacts(() =>
      json({ ...EMPTY, tagline: "Only a tagline." }),
    );
    await waitFor(() => screen.getByText("Only a tagline."));
    expect(container.querySelector(".title-facts")).toBeNull();
    expect(container.querySelector(".title-tagline")?.textContent).toBe(
      "Only a tagline.",
    );
  });

  it("renders nothing when every fact is empty", async () => {
    const { container, api } = renderFacts(() => json(EMPTY));
    await waitFor(() => expect(api.calls.length).toBeGreaterThan(0));
    await waitFor(() => expect(container.textContent).toBe(""));
    expect(container.querySelector(".title-facts")).toBeNull();
    expect(container.querySelector(".title-tagline")).toBeNull();
    expect(container.querySelector(".title-facts-loading")).toBeNull();
    expect(container.textContent).toBe("");
  });

  it("renders nothing on error", async () => {
    const { container } = renderFacts(() =>
      json({ detail: "TMDB is down", code: "network" }, 502),
    );
    await waitFor(() =>
      expect(container.querySelector(".title-facts-loading")).toBeNull(),
    );
    expect(container.textContent).toBe("");
  });

  it("shows two grey lines while loading", () => {
    const { container } = renderFacts(() => new Promise<Response>(() => {}));
    const loading = container.querySelector(".title-facts-loading");
    expect(loading).toBeTruthy();
    expect(loading?.getAttribute("aria-hidden")).toBe("true");
    expect(loading?.querySelectorAll(".skeleton")).toHaveLength(2);
  });
});
