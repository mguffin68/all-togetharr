import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { EpisodeProgress, SeriesStatusBadge, progressTone, seriesStatusLabel } from "./library/SeriesCardBits";

afterEach(() => cleanup());

describe("seriesStatusLabel", () => {
  it("maps known statuses", () => {
    expect(seriesStatusLabel("continuing")).toBe("Continuing");
    expect(seriesStatusLabel("ended")).toBe("Ended");
    expect(seriesStatusLabel("upcoming")).toBe("Upcoming");
  });

  it("returns null for anything else", () => {
    expect(seriesStatusLabel(null)).toBeNull();
    expect(seriesStatusLabel(undefined)).toBeNull();
    expect(seriesStatusLabel("rumored")).toBeNull();
    expect(seriesStatusLabel("")).toBeNull();
  });
});

describe("progressTone", () => {
  it("is complete-ended when ended and files >= total", () => {
    expect(progressTone("ended", 10, 10)).toBe("complete-ended");
  });

  it("is complete-continuing when not ended and files >= total", () => {
    expect(progressTone("continuing", 10, 10)).toBe("complete-continuing");
    expect(progressTone("upcoming", 3, 3)).toBe("complete-continuing");
    expect(progressTone(null, 3, 3)).toBe("complete-continuing");
  });

  it("is missing when files < total", () => {
    expect(progressTone("ended", 40, 20)).toBe("missing");
  });

  it("is empty when total <= 0", () => {
    expect(progressTone("continuing", 0, 0)).toBe("empty");
  });

  it("counts more files than total as complete", () => {
    expect(progressTone("ended", 5, 7)).toBe("complete-ended");
  });
});

describe("SeriesStatusBadge", () => {
  it("renders the pill with dot for a known status", () => {
    render(<SeriesStatusBadge status="ended" />);
    const text = screen.getByText("Ended");
    const pill = text.closest(".series-status");
    expect(pill).not.toBeNull();
    expect(pill?.classList.contains("series-status--ended")).toBe(true);
    const dot = pill?.querySelector(".series-status-dot");
    expect(dot).not.toBeNull();
    expect(dot?.getAttribute("aria-hidden")).toBe("true");
  });

  it("renders nothing for null status", () => {
    const { container } = render(<SeriesStatusBadge status={null} />);
    expect(container.firstChild).toBeNull();
  });
});

describe("EpisodeProgress", () => {
  it("renders a partial bar", () => {
    render(<EpisodeProgress status="continuing" total={40} files={20} />);
    const bar = screen.getByRole("progressbar", { name: "Episodes downloaded" });
    expect(bar.classList.contains("episode-progress--missing")).toBe(true);
    expect(bar.getAttribute("aria-valuenow")).toBe("20");
    expect(bar.getAttribute("aria-valuemax")).toBe("40");
    expect(bar.textContent).toContain("20 / 40");
    const fill = bar.querySelector(".episode-progress-fill") as HTMLElement;
    expect(fill).not.toBeNull();
    expect(fill.style.width).toBe("50%");
  });

  it("renders a complete ended bar", () => {
    render(<EpisodeProgress status="ended" total={10} files={10} />);
    const bar = screen.getByRole("progressbar", { name: "Episodes downloaded" });
    expect(bar.classList.contains("episode-progress--complete-ended")).toBe(true);
    const fill = bar.querySelector(".episode-progress-fill") as HTMLElement;
    expect(fill.style.width).toBe("100%");
    expect(bar.textContent).toContain("10 / 10");
  });

  it("clamps an over-full bar", () => {
    render(<EpisodeProgress status="ended" total={5} files={7} />);
    const bar = screen.getByRole("progressbar", { name: "Episodes downloaded" });
    const fill = bar.querySelector(".episode-progress-fill") as HTMLElement;
    expect(fill.style.width).toBe("100%");
    expect(bar.getAttribute("aria-valuenow")).toBe("5");
    expect(bar.textContent).toContain("7 / 5");
  });

  it("renders an empty bar without NaN width", () => {
    render(<EpisodeProgress status="continuing" total={0} files={0} />);
    const bar = screen.getByRole("progressbar", { name: "Episodes downloaded" });
    expect(bar.classList.contains("episode-progress--empty")).toBe(true);
    const fill = bar.querySelector(".episode-progress-fill") as HTMLElement;
    expect(fill.style.width).toBe("0%");
    expect(bar.textContent).toContain("0 / 0");
  });
});