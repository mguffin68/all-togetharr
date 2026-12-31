import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { RailNav, useRailScroll } from "./components/RailNav";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function setRailMetrics(
  el: HTMLElement,
  {
    clientWidth,
    scrollWidth,
    scrollLeft = 0,
  }: { clientWidth: number; scrollWidth: number; scrollLeft?: number },
) {
  Object.defineProperty(el, "clientWidth", { configurable: true, value: clientWidth });
  Object.defineProperty(el, "scrollWidth", { configurable: true, value: scrollWidth });
  el.scrollLeft = scrollLeft;
}

function mockRect(left: number, width: number): DOMRect {
  return {
    x: left,
    y: 0,
    left,
    right: left + width,
    top: 0,
    bottom: 200,
    width,
    height: 200,
    toJSON() {
      return {};
    },
  } as DOMRect;
}

function mockCardLayout(
  rail: HTMLElement,
  {
    clientWidth,
    cardWidth,
    gap = 12,
    paddingLeft = 14,
    paddingRight = paddingLeft,
    railLeft = 261,
    scrollLeft = 0,
  }: {
    clientWidth: number;
    cardWidth: number;
    gap?: number;
    paddingLeft?: number;
    paddingRight?: number;
    railLeft?: number;
    scrollLeft?: number;
  },
) {
  const cards = Array.from(rail.children) as HTMLElement[];
  const scrollWidth =
    paddingLeft +
    cards.length * cardWidth +
    Math.max(0, cards.length - 1) * gap +
    paddingRight;
  setRailMetrics(rail, { clientWidth, scrollWidth, scrollLeft });
  rail.style.paddingLeft = `${paddingLeft}px`;
  rail.getBoundingClientRect = () => mockRect(railLeft, clientWidth);
  cards.forEach((card, i) => {
    const contentLeft = paddingLeft + i * (cardWidth + gap);
    card.getBoundingClientRect = () =>
      mockRect(railLeft + contentLeft - rail.scrollLeft, cardWidth);
  });
  return { scrollWidth, maxScroll: Math.max(0, scrollWidth - clientWidth) };
}

function Harness({
  label = "Items",
  enabled = true,
  itemCount = 3,
  snaps,
  withImage = false,
  renderCards = false,
  conditionalRail = false,
}: {
  label?: string;
  enabled?: boolean;
  itemCount?: number;
  snaps?: boolean;
  withImage?: boolean;
  renderCards?: boolean;
  conditionalRail?: boolean;
}) {
  const rail = useRailScroll({ enabled, itemCount, snaps });
  const showRail = !conditionalRail || itemCount > 0;
  return (
    <section>
      <output data-testid="state">
        {JSON.stringify({
          hasOverflow: rail.hasOverflow,
          atStart: rail.atStart,
          atEnd: rail.atEnd,
        })}
      </output>
      <RailNav
        label={label}
        backDisabled={rail.atStart}
        forwardDisabled={rail.atEnd}
        onBack={() => rail.slide(-1)}
        onForward={() => rail.slide(1)}
      />
      {showRail ? (
        <div
          data-testid="rail"
          ref={rail.railRef}
          onScroll={rail.updateEdges}
        >
          {renderCards
            ? Array.from({ length: itemCount }, (_, i) => (
                <figure key={i}>Card {i + 1}</figure>
              ))
            : withImage
              ? <img src="/poster.jpg" alt="" />
              : null}
        </div>
      ) : null}
    </section>
  );
}

function readState() {
  return JSON.parse(screen.getByTestId("state").textContent!) as {
    hasOverflow: boolean;
    atStart: boolean;
    atEnd: boolean;
  };
}

describe("RailNav", () => {
  it("renders accessible back and forward buttons with disabled states and callbacks", () => {
    const onBack = vi.fn();
    const onForward = vi.fn();
    const { container, rerender } = render(
      <RailNav
        label="Continue watching"
        backDisabled={true}
        forwardDisabled={false}
        onBack={onBack}
        onForward={onForward}
      />,
    );
    const nav = container.querySelector(".discover-rail-nav") as HTMLElement;
    expect(nav).toBeTruthy();

    const back = within(nav).getByRole("button", {
      name: "Scroll Continue watching back",
    }) as HTMLButtonElement;
    const forward = within(nav).getByRole("button", {
      name: "Scroll Continue watching forward",
    }) as HTMLButtonElement;

    expect(back.textContent).toBe("‹");
    expect(forward.textContent).toBe("›");
    expect(back.disabled).toBe(true);
    expect(forward.disabled).toBe(false);

    fireEvent.click(back);
    fireEvent.click(forward);
    expect(onBack).not.toHaveBeenCalled();
    expect(onForward).toHaveBeenCalledTimes(1);

    rerender(
      <RailNav
        label="Continue watching"
        backDisabled={false}
        forwardDisabled={true}
        onBack={onBack}
        onForward={onForward}
      />,
    );
    expect(back.disabled).toBe(false);
    expect(forward.disabled).toBe(true);
    fireEvent.click(back);
    expect(onBack).toHaveBeenCalledTimes(1);
  });
});

describe("useRailScroll", () => {
  it("reports no overflow when scrollWidth <= clientWidth + 2 (including zoom rounding)", () => {
    render(<Harness />);
    const rail = screen.getByTestId("rail");

    for (const scrollWidth of [500, 501.5, 502]) {
      setRailMetrics(rail, { clientWidth: 500, scrollWidth, scrollLeft: 0 });
      fireEvent.scroll(rail);
      expect(readState()).toEqual({ hasOverflow: false, atStart: true, atEnd: true });
    }
  });

  it("uses 24 px slack at both ends for large overflows (maxScroll >= 50)", () => {
    render(<Harness />);
    const rail = screen.getByTestId("rail");
    setRailMetrics(rail, { clientWidth: 500, scrollWidth: 1000, scrollLeft: 0 });
    fireEvent.scroll(rail);
    expect(readState()).toEqual({ hasOverflow: true, atStart: true, atEnd: false });

    // Snapped start at 14 px and edge of 24 px slack.
    for (const scrollLeft of [14, 24]) {
      rail.scrollLeft = scrollLeft;
      fireEvent.scroll(rail);
      expect(readState()).toEqual({ hasOverflow: true, atStart: true, atEnd: false });
    }

    // Middle: both arrows enabled.
    for (const scrollLeft of [25, 250, 475]) {
      rail.scrollLeft = scrollLeft;
      fireEvent.scroll(rail);
      expect(readState()).toEqual({ hasOverflow: true, atStart: false, atEnd: false });
    }

    // Snapped end at maxScroll - 24 (476), zoom-rounded 498.5, and exact end 500.
    for (const scrollLeft of [476, 498.5, 500]) {
      rail.scrollLeft = scrollLeft;
      fireEvent.scroll(rail);
      expect(readState()).toEqual({ hasOverflow: true, atStart: false, atEnd: true });
    }
  });

  it("scales slack symmetrically for small overflows so both arrows are never disabled at once", () => {
    render(<Harness />);
    const rail = screen.getByTestId("rail");

    // 4 cards at 1280 px with scrollbar: maxScroll = 22 -> slack = Math.floor(20 / 2) = 10.
    setRailMetrics(rail, { clientWidth: 602, scrollWidth: 624, scrollLeft: 0 });
    fireEvent.scroll(rail);
    expect(readState()).toEqual({ hasOverflow: true, atStart: true, atEnd: false });

    rail.scrollLeft = 10;
    fireEvent.scroll(rail);
    expect(readState()).toEqual({ hasOverflow: true, atStart: true, atEnd: false });

    rail.scrollLeft = 11;
    fireEvent.scroll(rail);
    expect(readState()).toEqual({ hasOverflow: true, atStart: false, atEnd: false });

    rail.scrollLeft = 12;
    fireEvent.scroll(rail);
    expect(readState()).toEqual({ hasOverflow: true, atStart: false, atEnd: true });

    rail.scrollLeft = 22;
    fireEvent.scroll(rail);
    expect(readState()).toEqual({ hasOverflow: true, atStart: false, atEnd: true });

    // Minimal overflow: maxScroll = 3 -> slack = 0.
    setRailMetrics(rail, { clientWidth: 500, scrollWidth: 503, scrollLeft: 0 });
    fireEvent.scroll(rail);
    expect(readState()).toEqual({ hasOverflow: true, atStart: true, atEnd: false });

    rail.scrollLeft = 3;
    fireEvent.scroll(rail);
    expect(readState()).toEqual({ hasOverflow: true, atStart: false, atEnd: true });
  });

  it("updates edges via ResizeObserver without a window resize and disconnects on unmount", () => {
    let observedCallback: ResizeObserverCallback | null = null;
    const observe = vi.fn();
    const disconnect = vi.fn();

    class FakeResizeObserver {
      constructor(cb: ResizeObserverCallback) {
        observedCallback = cb;
      }
      observe = observe;
      unobserve = vi.fn();
      disconnect = disconnect;
    }

    vi.stubGlobal("ResizeObserver", FakeResizeObserver);

    const { unmount } = render(<Harness />);
    const rail = screen.getByTestId("rail");
    expect(observe).toHaveBeenCalledWith(rail);
    expect(readState()).toEqual({ hasOverflow: false, atStart: true, atEnd: true });

    setRailMetrics(rail, { clientWidth: 500, scrollWidth: 900, scrollLeft: 0 });
    act(() => {
      observedCallback?.([], {} as ResizeObserver);
    });
    expect(readState()).toEqual({ hasOverflow: true, atStart: true, atEnd: false });

    unmount();
    expect(disconnect).toHaveBeenCalledTimes(1);
  });

  it("falls back to window resize when ResizeObserver is undefined and removes the listener on unmount", () => {
    vi.stubGlobal("ResizeObserver", undefined);
    const addSpy = vi.spyOn(window, "addEventListener");
    const removeSpy = vi.spyOn(window, "removeEventListener");

    const { unmount } = render(<Harness />);
    const rail = screen.getByTestId("rail");
    expect(readState()).toEqual({ hasOverflow: false, atStart: true, atEnd: true });

    const resizeAddCall = addSpy.mock.calls.find(([type]) => type === "resize");
    expect(resizeAddCall).toBeTruthy();
    const resizeListener = resizeAddCall![1];

    setRailMetrics(rail, { clientWidth: 500, scrollWidth: 900, scrollLeft: 0 });
    fireEvent(window, new Event("resize"));
    expect(readState()).toEqual({ hasOverflow: true, atStart: true, atEnd: false });

    unmount();
    expect(removeSpy).toHaveBeenCalledWith("resize", resizeListener);
  });

  it("attaches ResizeObserver when the rail mounts lazily on 0 -> N -> 0 item transitions", () => {
    let observedCallback: ResizeObserverCallback | null = null;
    const observe = vi.fn();
    const disconnect = vi.fn();

    class FakeResizeObserver {
      constructor(cb: ResizeObserverCallback) {
        observedCallback = cb;
      }
      observe = observe;
      unobserve = vi.fn();
      disconnect = disconnect;
    }

    vi.stubGlobal("ResizeObserver", FakeResizeObserver);

    const { rerender } = render(<Harness itemCount={0} conditionalRail />);
    expect(screen.queryByTestId("rail")).toBeNull();
    expect(observe).not.toHaveBeenCalled();

    rerender(<Harness itemCount={3} conditionalRail />);
    const rail = screen.getByTestId("rail");
    expect(observe).toHaveBeenCalledTimes(1);
    expect(observe).toHaveBeenCalledWith(rail);

    setRailMetrics(rail, { clientWidth: 500, scrollWidth: 900, scrollLeft: 0 });
    act(() => {
      observedCallback?.([], {} as ResizeObserver);
    });
    expect(readState()).toEqual({ hasOverflow: true, atStart: true, atEnd: false });

    rerender(<Harness itemCount={0} conditionalRail />);
    expect(screen.queryByTestId("rail")).toBeNull();
    expect(disconnect).toHaveBeenCalledTimes(1);
  });

  it("recomputes edges on capture-phase load and error events from child images", () => {
    render(<Harness withImage />);
    const rail = screen.getByTestId("rail");
    const img = rail.querySelector("img") as HTMLImageElement;
    expect(readState()).toEqual({ hasOverflow: false, atStart: true, atEnd: true });

    setRailMetrics(rail, { clientWidth: 500, scrollWidth: 900, scrollLeft: 0 });
    act(() => {
      img.dispatchEvent(new Event("load", { bubbles: false }));
    });
    expect(readState()).toEqual({ hasOverflow: true, atStart: true, atEnd: false });

    setRailMetrics(rail, { clientWidth: 900, scrollWidth: 900, scrollLeft: 0 });
    act(() => {
      img.dispatchEvent(new Event("error", { bubbles: false }));
    });
    expect(readState()).toEqual({ hasOverflow: false, atStart: true, atEnd: true });
  });

  it("slides with clientWidth - 140 (min 140) and falls back cleanly when scrollBy is absent", () => {
    render(<Harness label="Now playing" />);
    const rail = screen.getByTestId("rail");
    const back = screen.getByRole("button", { name: "Scroll Now playing back" });
    const forward = screen.getByRole("button", { name: "Scroll Now playing forward" });

    // Wide rail with scrollBy present.
    setRailMetrics(rail, { clientWidth: 500, scrollWidth: 1200, scrollLeft: 200 });
    const scrollBy = vi.fn();
    rail.scrollBy = scrollBy;
    fireEvent.scroll(rail);

    fireEvent.click(forward);
    expect(scrollBy).toHaveBeenLastCalledWith({ left: 360, behavior: "smooth" });
    fireEvent.click(back);
    expect(scrollBy).toHaveBeenLastCalledWith({ left: -360, behavior: "smooth" });

    // Narrow rail clamps step to at least 140 px.
    setRailMetrics(rail, { clientWidth: 200, scrollWidth: 800, scrollLeft: 200 });
    fireEvent.scroll(rail);
    fireEvent.click(forward);
    expect(scrollBy).toHaveBeenLastCalledWith({ left: 140, behavior: "smooth" });
    fireEvent.click(back);
    expect(scrollBy).toHaveBeenLastCalledWith({ left: -140, behavior: "smooth" });

    // Fallback when scrollBy is unavailable: clamps scrollLeft and updates edge state.
    Object.defineProperty(rail, "scrollBy", { configurable: true, value: undefined });
    setRailMetrics(rail, { clientWidth: 500, scrollWidth: 800, scrollLeft: 0 });
    fireEvent.scroll(rail);
    expect(readState()).toEqual({ hasOverflow: true, atStart: true, atEnd: false });

    fireEvent.click(forward);
    expect(rail.scrollLeft).toBe(300);
    expect(readState()).toEqual({ hasOverflow: true, atStart: false, atEnd: true });

    fireEvent.click(back);
    expect(rail.scrollLeft).toBe(0);
    expect(readState()).toEqual({ hasOverflow: true, atStart: true, atEnd: false });
  });

  it("slides with behavior auto when reduced motion is preferred", () => {
    vi.stubGlobal(
      "matchMedia",
      vi.fn((query: string) => ({
        matches: query === "(prefers-reduced-motion: reduce)",
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
      })),
    );
    render(<Harness label="Now playing" />);
    const rail = screen.getByTestId("rail");
    const forward = screen.getByRole("button", { name: "Scroll Now playing forward" });

    setRailMetrics(rail, { clientWidth: 500, scrollWidth: 1200, scrollLeft: 200 });
    const scrollBy = vi.fn();
    rail.scrollBy = scrollBy;
    fireEvent.scroll(rail);

    fireEvent.click(forward);
    expect(scrollBy).toHaveBeenLastCalledWith({ left: 360, behavior: "auto" });
  });

  it("defaults to Discover behavior (normal step and 24 px slack) when snaps is omitted", () => {
    render(<Harness label="Discover" itemCount={8} renderCards />);
    const rail = screen.getByTestId("rail");
    const back = screen.getByRole("button", { name: "Scroll Discover back" });
    const forward = screen.getByRole("button", { name: "Scroll Discover forward" });

    mockCardLayout(rail, { clientWidth: 610, cardWidth: 140, scrollLeft: 0 });
    const scrollBy = vi.fn();
    rail.scrollBy = scrollBy;
    fireEvent.scroll(rail);

    // Normal step (610 - 140 = 470), not whole-card step (456).
    fireEvent.click(forward);
    expect(scrollBy).toHaveBeenLastCalledWith({ left: 470, behavior: "smooth" });

    // Discover's 24 px slack cap at both ends (maxScroll = 622).
    rail.scrollLeft = 24;
    fireEvent.scroll(rail);
    expect(readState()).toEqual({ hasOverflow: true, atStart: true, atEnd: false });

    rail.scrollLeft = 598;
    fireEvent.scroll(rail);
    expect(readState()).toEqual({ hasOverflow: true, atStart: false, atEnd: true });

    rail.scrollLeft = 622;
    fireEvent.scroll(rail);
    fireEvent.click(back);
    expect(scrollBy).toHaveBeenLastCalledWith({ left: -470, behavior: "smooth" });
  });

  it("caps unsnapped (snaps: false) edge slack at 2 px and scales down for tiny overflows", () => {
    render(<Harness label="Continue watching" itemCount={8} snaps={false} renderCards />);
    const rail = screen.getByTestId("rail");

    // Large overflow (maxScroll = 622): cap is 2 px, not 24 px.
    setRailMetrics(rail, { clientWidth: 610, scrollWidth: 1232, scrollLeft: 0 });
    fireEvent.scroll(rail);
    expect(readState()).toEqual({ hasOverflow: true, atStart: true, atEnd: false });

    for (const scrollLeft of [0, 2]) {
      rail.scrollLeft = scrollLeft;
      fireEvent.scroll(rail);
      expect(readState()).toEqual({ hasOverflow: true, atStart: true, atEnd: false });
    }

    for (const scrollLeft of [3, 24, 300, 598, 619]) {
      rail.scrollLeft = scrollLeft;
      fireEvent.scroll(rail);
      expect(readState()).toEqual({ hasOverflow: true, atStart: false, atEnd: false });
    }

    for (const scrollLeft of [620, 620.5, 622]) {
      rail.scrollLeft = scrollLeft;
      fireEvent.scroll(rail);
      expect(readState()).toEqual({ hasOverflow: true, atStart: false, atEnd: true });
    }

    // Small overflow: maxScroll = 14 -> slack = 2.
    setRailMetrics(rail, { clientWidth: 610, scrollWidth: 624, scrollLeft: 3 });
    fireEvent.scroll(rail);
    expect(readState()).toEqual({ hasOverflow: true, atStart: false, atEnd: false });
    rail.scrollLeft = 12;
    fireEvent.scroll(rail);
    expect(readState()).toEqual({ hasOverflow: true, atStart: false, atEnd: true });

    // Tiny overflows: maxScroll = 4 -> slack = 1; maxScroll = 3 -> slack = 0.
    setRailMetrics(rail, { clientWidth: 500, scrollWidth: 504, scrollLeft: 1 });
    fireEvent.scroll(rail);
    expect(readState()).toEqual({ hasOverflow: true, atStart: true, atEnd: false });
    rail.scrollLeft = 2;
    fireEvent.scroll(rail);
    expect(readState()).toEqual({ hasOverflow: true, atStart: false, atEnd: false });
    rail.scrollLeft = 3;
    fireEvent.scroll(rail);
    expect(readState()).toEqual({ hasOverflow: true, atStart: false, atEnd: true });

    setRailMetrics(rail, { clientWidth: 500, scrollWidth: 503, scrollLeft: 1 });
    fireEvent.scroll(rail);
    expect(readState()).toEqual({ hasOverflow: true, atStart: false, atEnd: false });
  });

  it("slides unsnapped rails by whole-card steps at several desktop and mobile widths", () => {
    const { rerender } = render(
      <Harness label="Continue watching" itemCount={9} snaps={false} renderCards />,
    );
    const rail = screen.getByTestId("rail");
    const back = screen.getByRole("button", { name: "Scroll Continue watching back" });
    const forward = screen.getByRole("button", { name: "Scroll Continue watching forward" });
    const scrollBy = vi.fn();
    rail.scrollBy = scrollBy;

    // Desktop 140 px cards (stride 152) and mobile 96 px cards (stride 108).
    const cases = [
      { clientWidth: 350, cardWidth: 140, expected: 152 }, // normal 210 -> 1 * 152
      { clientWidth: 450, cardWidth: 140, expected: 304 }, // normal 310 -> 2 * 152
      { clientWidth: 604, cardWidth: 140, expected: 456 }, // normal 464 -> 3 * 152
      { clientWidth: 610, cardWidth: 140, expected: 456 }, // normal 470 -> 3 * 152
      { clientWidth: 930, cardWidth: 140, expected: 760 }, // normal 790 -> 5 * 152
      { clientWidth: 200, cardWidth: 96, expected: 108 }, // normal 140 -> 1 * 108
      { clientWidth: 375, cardWidth: 96, expected: 216 }, // normal 235 -> 2 * 108
    ];

    for (const { clientWidth, cardWidth, expected } of cases) {
      mockCardLayout(rail, { clientWidth, cardWidth, scrollLeft: 100 });
      fireEvent.scroll(rail);

      fireEvent.click(forward);
      expect(scrollBy).toHaveBeenLastCalledWith({ left: expected, behavior: "smooth" });
      fireEvent.click(back);
      expect(scrollBy).toHaveBeenLastCalledWith({ left: -expected, behavior: "smooth" });
    }

    // Falls back to normal step when layout cannot be measured (jsdom rects all 0).
    rerender(<Harness label="Continue watching" itemCount={5} snaps={false} renderCards />);
    setRailMetrics(rail, { clientWidth: 610, scrollWidth: 776, scrollLeft: 0 });
    Array.from(rail.children).forEach((card) => {
      (card as HTMLElement).getBoundingClientRect = () => mockRect(0, 0);
    });
    fireEvent.scroll(rail);
    fireEvent.click(forward);
    expect(scrollBy).toHaveBeenLastCalledWith({ left: 470, behavior: "smooth" });

    // Falls back to normal step when fewer than 2 cards exist.
    rerender(<Harness label="Continue watching" itemCount={1} snaps={false} renderCards />);
    setRailMetrics(rail, { clientWidth: 610, scrollWidth: 800, scrollLeft: 0 });
    fireEvent.scroll(rail);
    fireEvent.click(forward);
    expect(scrollBy).toHaveBeenLastCalledWith({ left: 470, behavior: "smooth" });

    // Works when scrollBy is unavailable (direct scrollLeft fallback).
    Object.defineProperty(rail, "scrollBy", { configurable: true, value: undefined });
    rerender(<Harness label="Continue watching" itemCount={8} snaps={false} renderCards />);
    mockCardLayout(rail, { clientWidth: 610, cardWidth: 140, scrollLeft: 0 });
    fireEvent.scroll(rail);
    fireEvent.click(forward);
    expect(rail.scrollLeft).toBe(456);
    expect(readState()).toEqual({ hasOverflow: true, atStart: false, atEnd: false });
  });

  it("steps one whole card on narrow rows when stride fits, and falls back to normal step when cards are wider than the row", () => {
    const { rerender } = render(
      <Harness label="Continue watching" itemCount={6} snaps={false} renderCards />,
    );
    const rail = screen.getByTestId("rail");
    const back = screen.getByRole("button", { name: "Scroll Continue watching back" });
    const forward = screen.getByRole("button", { name: "Scroll Continue watching forward" });
    const scrollBy = vi.fn();
    rail.scrollBy = scrollBy;

    // Narrow rows with 140 px cards (stride 152): normalStep (140..151) < 152,
    // and stride <= clientWidth, so step is 1 whole card (152).
    for (const clientWidth of [152, 200, 250, 291]) {
      mockCardLayout(rail, { clientWidth, cardWidth: 140, scrollLeft: 100 });
      fireEvent.scroll(rail);

      fireEvent.click(forward);
      expect(scrollBy).toHaveBeenLastCalledWith({ left: 152, behavior: "smooth" });
      fireEvent.click(back);
      expect(scrollBy).toHaveBeenLastCalledWith({ left: -152, behavior: "smooth" });
    }

    // Oversized cards where stride > clientWidth fall back to normalStep.
    rerender(<Harness label="Continue watching" itemCount={3} snaps={false} renderCards />);
    mockCardLayout(rail, { clientWidth: 350, cardWidth: 400, scrollLeft: 200 });
    fireEvent.scroll(rail);
    fireEvent.click(forward);
    expect(scrollBy).toHaveBeenLastCalledWith({ left: 210, behavior: "smooth" });
    fireEvent.click(back);
    expect(scrollBy).toHaveBeenLastCalledWith({ left: -210, behavior: "smooth" });

    mockCardLayout(rail, { clientWidth: 150, cardWidth: 140, scrollLeft: 200 });
    fireEvent.scroll(rail);
    fireEvent.click(forward);
    expect(scrollBy).toHaveBeenLastCalledWith({ left: 140, behavior: "smooth" });
    fireEvent.click(back);
    expect(scrollBy).toHaveBeenLastCalledWith({ left: -140, behavior: "smooth" });
  });

  it("ensures an enabled arrow always moves the row, including near ends and tiny overflows", () => {
    render(<Harness label="Continue watching" itemCount={8} snaps={false} renderCards />);
    const rail = screen.getByTestId("rail");
    const back = screen.getByRole("button", {
      name: "Scroll Continue watching back",
    }) as HTMLButtonElement;
    const forward = screen.getByRole("button", {
      name: "Scroll Continue watching forward",
    }) as HTMLButtonElement;

    const attachClampingScrollBy = (maxScroll: number) => {
      rail.scrollBy = ((arg?: ScrollToOptions | number) => {
        const left = typeof arg === "number" ? arg : (arg?.left ?? 0);
        rail.scrollLeft = Math.max(0, Math.min(maxScroll, rail.scrollLeft + left));
      }) as typeof rail.scrollBy;
    };

    // Boundary positions just inside the 2 px slack on a large overflow (maxScroll = 622).
    const { maxScroll } = mockCardLayout(rail, {
      clientWidth: 610,
      cardWidth: 140,
      scrollLeft: 0,
    });
    attachClampingScrollBy(maxScroll);

    rail.scrollLeft = maxScroll - 3;
    fireEvent.scroll(rail);
    expect(forward.disabled).toBe(false);
    fireEvent.click(forward);
    expect(rail.scrollLeft).toBe(maxScroll);
    fireEvent.scroll(rail);
    expect(forward.disabled).toBe(true);

    rail.scrollLeft = 3;
    fireEvent.scroll(rail);
    expect(back.disabled).toBe(false);
    fireEvent.click(back);
    expect(rail.scrollLeft).toBe(0);
    fireEvent.scroll(rail);
    expect(back.disabled).toBe(true);

    // Tiny overflows (maxScroll = 3, 4, 5, 6, 14): both directions always move.
    for (const tinyMax of [3, 4, 5, 6, 14]) {
      setRailMetrics(rail, { clientWidth: 500, scrollWidth: 500 + tinyMax, scrollLeft: 0 });
      attachClampingScrollBy(tinyMax);
      fireEvent.scroll(rail);
      expect(back.disabled).toBe(true);
      expect(forward.disabled).toBe(false);

      fireEvent.click(forward);
      expect(rail.scrollLeft).toBeGreaterThan(0);
      expect(rail.scrollLeft).toBe(tinyMax);
      fireEvent.scroll(rail);
      expect(forward.disabled).toBe(true);
      expect(back.disabled).toBe(false);

      fireEvent.click(back);
      expect(rail.scrollLeft).toBeLessThan(tinyMax);
      expect(rail.scrollLeft).toBe(0);
      fireEvent.scroll(rail);
      expect(back.disabled).toBe(true);
    }
  });

  it("never skips a card and always moves when an arrow is enabled across widths 200..1300 and 2..9 cards (140 px and 96 px)", () => {
    const gap = 12;
    const padding = 14;
    let railApi!: ReturnType<typeof useRailScroll>;

    function Probe({ itemCount }: { itemCount: number }) {
      railApi = useRailScroll({ itemCount, snaps: false });
      return (
        <div data-testid="probe-rail" ref={railApi.railRef}>
          {Array.from({ length: itemCount }, (_, i) => (
            <figure key={i}>Card {i + 1}</figure>
          ))}
        </div>
      );
    }

    const { rerender } = render(<Probe itemCount={2} />);
    const rail = screen.getByTestId("probe-rail");

    for (const cardWidth of [140, 96]) {
      const stride = cardWidth + gap;
      for (let itemCount = 2; itemCount <= 9; itemCount++) {
        rerender(<Probe itemCount={itemCount} />);
        const cards = Array.from(rail.children) as HTMLElement[];
        const scrollWidth =
          padding + itemCount * cardWidth + (itemCount - 1) * gap + padding;
        Object.defineProperty(rail, "scrollWidth", {
          configurable: true,
          value: scrollWidth,
        });
        cards.forEach((card, i) => {
          const left = padding + i * stride;
          card.getBoundingClientRect = () => mockRect(left - rail.scrollLeft, cardWidth);
        });

        let currentMaxScroll = 0;
        rail.scrollBy = ((arg?: ScrollToOptions | number) => {
          const left = typeof arg === "number" ? arg : (arg?.left ?? 0);
          rail.scrollLeft = Math.max(0, Math.min(currentMaxScroll, rail.scrollLeft + left));
        }) as typeof rail.scrollBy;

        for (let clientWidth = 200; clientWidth <= 1300; clientWidth++) {
          const maxScroll = Math.max(0, scrollWidth - clientWidth);
          if (maxScroll <= 2) continue;
          currentMaxScroll = maxScroll;
          Object.defineProperty(rail, "clientWidth", {
            configurable: true,
            value: clientWidth,
          });
          rail.scrollLeft = 0;
          const slack = Math.min(2, Math.floor((maxScroll - 2) / 2));

          const recordVisible = (seen: Set<number>) => {
            for (let i = 0; i < itemCount; i++) {
              const left = padding + i * stride;
              const right = left + cardWidth;
              if (left >= rail.scrollLeft && right <= rail.scrollLeft + clientWidth) {
                seen.add(i);
              }
            }
          };

          const forwardSeen = new Set<number>();
          recordVisible(forwardSeen);
          let clicks = 0;
          while (rail.scrollLeft < maxScroll - slack) {
            const prev = rail.scrollLeft;
            railApi.slide(1);
            expect(rail.scrollLeft).toBeGreaterThan(prev);
            recordVisible(forwardSeen);
            expect(++clicks).toBeLessThan(30);
          }
          expect(rail.scrollLeft).toBeGreaterThanOrEqual(maxScroll - slack);
          expect(forwardSeen.size).toBe(itemCount);

          const backSeen = new Set<number>();
          recordVisible(backSeen);
          clicks = 0;
          while (rail.scrollLeft > slack) {
            const prev = rail.scrollLeft;
            railApi.slide(-1);
            expect(rail.scrollLeft).toBeLessThan(prev);
            recordVisible(backSeen);
            expect(++clicks).toBeLessThan(30);
          }
          expect(rail.scrollLeft).toBeLessThanOrEqual(slack);
          expect(backSeen.size).toBe(itemCount);
        }
      }
    }
  });
});
