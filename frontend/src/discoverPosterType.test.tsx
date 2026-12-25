import { cleanup, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it } from "vitest";
import { DiscoverPoster } from "./discover/DiscoverRowPanel";

afterEach(() => { cleanup(); });

type PosterItem = {
  tmdb_id: number;
  type: "movie" | "series";
  name: string;
  poster_path: string | null;
  in_library: null;
  requested: boolean;
};

const item = (overrides: Partial<PosterItem> = {}): PosterItem => ({
  tmdb_id: 1,
  type: "movie",
  name: "Arrival",
  poster_path: "/p.jpg",
  in_library: null,
  requested: false,
  ...overrides,
});

function renderPoster(overrides: Partial<PosterItem> = {}) {
  render(
    <MemoryRouter>
      <DiscoverPoster item={item(overrides)} href="/discover/movie/1" />
    </MemoryRouter>,
  );
  return within(screen.getByRole("figure"));
}

describe("DiscoverPoster type tag", () => {
  it("tags a movie poster Movie", () => {
    const figure = renderPoster({ type: "movie" });
    const tag = figure.getByText("Movie");
    expect(tag.classList.contains("poster-type")).toBe(true);
    expect(tag.classList.contains("poster-type--movie")).toBe(true);
    expect(tag.getAttribute("aria-hidden")).toBe("true");
  });

  it("tags a series poster Series", () => {
    const figure = renderPoster({ type: "series" });
    const tag = figure.getByText("Series");
    expect(tag.classList.contains("poster-type")).toBe(true);
    expect(tag.classList.contains("poster-type--series")).toBe(true);
    expect(tag.getAttribute("aria-hidden")).toBe("true");
  });

  it("tags a poster without art", () => {
    const figure = renderPoster({ poster_path: null });
    expect(figure.getByText("Arrival", { selector: ".poster-nope span" })).not.toBeNull();
    expect(figure.getByText("Movie").classList.contains("poster-type--movie")).toBe(true);
  });

  it("names the poster link after the title", () => {
    const figure = renderPoster();
    const link = figure.getByRole("link", { name: "Arrival" });
    expect(link.getAttribute("href")).toBe("/discover/movie/1");
    expect(figure.queryByRole("link", { name: "Movie" })).toBeNull();
  });
});