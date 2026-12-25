import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError, fetchApi } from "./api";
import TmdbKeyNeeded, { isTmdbKeyMissing } from "./components/TmdbKeyNeeded";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("ApiError code", () => {
  it("reads the code from the error body", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        new Response(
          JSON.stringify({ detail: "TMDB API key is not configured", code: "not_configured" }),
          { status: 503, headers: { "Content-Type": "application/json" } },
        ),
      ),
    );

    await expect(fetchApi("/api/v1/discover/trending")).rejects.toMatchObject({
      status: 503,
      message: "TMDB API key is not configured",
      code: "not_configured",
    });
  });

  it("leaves the code undefined when the body has none", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        new Response(JSON.stringify({ detail: "Slow down" }), {
          status: 503,
          headers: { "Content-Type": "application/json" },
        }),
      ),
    );

    let caught: unknown;
    try {
      await fetchApi("/api/v1/discover/trending");
    } catch (err) {
      caught = err;
    }
    expect(caught).toBeInstanceOf(ApiError);
    expect((caught as ApiError).code).toBeUndefined();
  });
});

describe("isTmdbKeyMissing", () => {
  it("is true for status 503 with code not_configured", () => {
    expect(isTmdbKeyMissing(new ApiError(503, "TMDB API key is not configured", "not_configured"))).toBe(true);
    expect(isTmdbKeyMissing({ status: 503, code: "not_configured" })).toBe(false);
  });

  it("is false for a 503 rate limit without the code", () => {
    expect(isTmdbKeyMissing(new ApiError(503, "Rate limited"))).toBe(false);
    expect(isTmdbKeyMissing(new ApiError(503, "Rate limited", "rate_limited"))).toBe(false);
  });

  it("is false for other statuses even with the same code", () => {
    expect(isTmdbKeyMissing(new ApiError(502, "Bad gateway", "not_configured"))).toBe(false);
    expect(isTmdbKeyMissing(new ApiError(500, "Server error", "not_configured"))).toBe(false);
  });

  it("is false for non-API errors", () => {
    expect(isTmdbKeyMissing(new Error("boom"))).toBe(false);
    expect(isTmdbKeyMissing(null)).toBe(false);
    expect(isTmdbKeyMissing(undefined)).toBe(false);
  });
});

function renderNeeded(role: string | null, discover = false) {
  return render(
    <MemoryRouter>
      <TmdbKeyNeeded role={role} discover={discover} />
    </MemoryRouter>,
  );
}

describe("TmdbKeyNeeded", () => {
  it("admin on Discover sees the link to Settings > Media", () => {
    renderNeeded("admin", true);
    expect(screen.getByText(/Discover needs a TMDB API key\. It's free\./)).toBeTruthy();
    const link = screen.getByRole("link", { name: "Add your TMDB key" });
    expect(link.getAttribute("href")).toBe("/settings/media");
  });

  it("non-admin on Discover sees the ask-your-admin text and no link", () => {
    for (const role of ["manager", "requester", "viewer", null]) {
      renderNeeded(role, true);
      expect(
        screen.getByText("Discover isn't set up yet. Ask your admin to add a TMDB API key."),
      ).toBeTruthy();
      expect(screen.queryByRole("link")).toBeNull();
      cleanup();
    }
  });

  it("admin on other TMDB pages sees the This text and the link", () => {
    renderNeeded("admin");
    expect(screen.getByText(/This needs a TMDB API key\. It's free\./)).toBeTruthy();
    const link = screen.getByRole("link", { name: "Add your TMDB key" });
    expect(link.getAttribute("href")).toBe("/settings/media");
  });

  it("non-admin on other TMDB pages sees the This text and no link", () => {
    renderNeeded("requester");
    expect(
      screen.getByText("This isn't set up yet. Ask your admin to add a TMDB API key."),
    ).toBeTruthy();
    expect(screen.queryByRole("link")).toBeNull();
  });

  it("uses the link class on the admin link so it looks clickable", () => {
    renderNeeded("admin", true);
    expect(screen.getByRole("link", { name: "Add your TMDB key" }).classList.contains("link")).toBe(true);
    cleanup();
    renderNeeded("admin");
    expect(screen.getByRole("link", { name: "Add your TMDB key" }).classList.contains("link")).toBe(true);
  });

  it("uses the neutral panel-off class rather than panel-error and is not an alert", () => {
    const { container } = renderNeeded("admin", true);
    expect(container.querySelector(".panel-off")).toBeTruthy();
    expect(container.querySelector(".panel-error")).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
  });
});
