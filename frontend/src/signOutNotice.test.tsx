import { cleanup, render, screen, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import SignOutNotice, { SignOutContext, type SignOutState } from "./auth/SignOutNotice";
import PhoneShell, { type PhoneShellProps } from "./phone/PhoneShell";
import SetupFrame from "./setup/SetupFrame";
import Shell from "./shell/Shell";
import { fakeApi, json } from "./test/fakeApi";
import { ThemeProvider } from "./theme";

const MESSAGE = "Couldn't sign out. You're still signed in.";

function state(overrides: Partial<SignOutState> = {}): SignOutState {
  return { failures: 1, pending: false, retry: vi.fn(), ...overrides };
}

beforeEach(() => {
  localStorage.clear();
  vi.stubGlobal(
    "matchMedia",
    vi.fn(() => ({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() })),
  );
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("SignOutNotice", () => {
  it("renders nothing with 0 failures", () => {
    const { container } = render(
      <SignOutContext value={state({ failures: 0 })}>
        <SignOutNotice />
      </SignOutContext>,
    );
    expect(container.innerHTML).toBe("");
  });

  it("renders nothing without a provider", () => {
    const { container } = render(<SignOutNotice />);
    expect(container.innerHTML).toBe("");
  });

  it("shows the exact alert text and a Try again button with 1 failure", () => {
    render(
      <SignOutContext value={state({ failures: 1 })}>
        <SignOutNotice />
      </SignOutContext>,
    );

    const alert = screen.getByRole("alert");
    expect(alert.textContent).toBe(MESSAGE);
    expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy();
  });

  it("announces a second failure with a new alert element while keeping the button and focus", () => {
    const ctx = state({ failures: 1 });
    const { rerender } = render(
      <SignOutContext value={ctx}>
        <SignOutNotice />
      </SignOutContext>,
    );

    const firstAlert = screen.getByRole("alert");
    const firstButton = screen.getByRole("button", { name: "Try again" });
    firstButton.focus();
    expect(document.activeElement).toBe(firstButton);

    rerender(
      <SignOutContext value={{ ...ctx, failures: 2 }}>
        <SignOutNotice />
      </SignOutContext>,
    );

    const secondAlert = screen.getByRole("alert");
    const secondButton = screen.getByRole("button", { name: "Try again" });
    expect(secondAlert).not.toBe(firstAlert);
    expect(secondAlert.textContent).toBe(MESSAGE);
    expect(secondButton).toBe(firstButton);
    expect(document.activeElement).toBe(firstButton);
  });

  it("shows Signing out… with aria-disabled and no disabled attribute while pending", () => {
    render(
      <SignOutContext value={state({ pending: true })}>
        <SignOutNotice />
      </SignOutContext>,
    );

    const button = screen.getByRole("button", { name: "Signing out…" });
    expect(button.getAttribute("aria-disabled")).toBe("true");
    expect(button.hasAttribute("disabled")).toBe(false);
  });

  it("calls retry once on click", async () => {
    const retry = vi.fn();
    render(
      <SignOutContext value={state({ retry })}>
        <SignOutNotice />
      </SignOutContext>,
    );

    await userEvent.setup().click(screen.getByRole("button", { name: "Try again" }));
    expect(retry).toHaveBeenCalledTimes(1);
  });
});

describe("SignOutNotice in its frames", () => {
  const client = () => new QueryClient({ defaultOptions: { queries: { retry: false } } });

  it("shows once inside main in Shell", () => {
    render(
      <MemoryRouter>
        <QueryClientProvider client={client()}>
          <ThemeProvider>
            <SignOutContext value={state({ failures: 1 })}>
              <Shell user={{ name: "alice" }} onLogout={() => {}} role="admin">
                <p>Body</p>
              </Shell>
            </SignOutContext>
          </ThemeProvider>
        </QueryClientProvider>
      </MemoryRouter>,
    );

    const main = screen.getByRole("main");
    expect(within(main).getAllByText(MESSAGE)).toHaveLength(1);
    expect(within(main).getByRole("alert").textContent).toBe(MESSAGE);
    expect(within(main).getByRole("button", { name: "Try again" })).toBeTruthy();
  });

  it("shows once inside main in SetupFrame", () => {
    render(
      <ThemeProvider>
        <SignOutContext value={state({ failures: 1 })}>
          <SetupFrame title="Set up All-Togetharr">
            <p>Body</p>
          </SetupFrame>
        </SignOutContext>
      </ThemeProvider>,
    );

    const main = screen.getByRole("main");
    expect(within(main).getAllByText(MESSAGE)).toHaveLength(1);
    expect(within(main).getByRole("alert").textContent).toBe(MESSAGE);
    expect(within(main).getByRole("button", { name: "Try again" })).toBeTruthy();
  });

  function phoneProps(overrides: Partial<PhoneShellProps> = {}): PhoneShellProps {
    return {
      apiStatus: "ok",
      healthError: null,
      user: { name: "alice" },
      role: "admin",
      onLogout: vi.fn(),
      onRetry: vi.fn(),
      isRetrying: false,
      setupQuery: { isLoading: false, data: { required: false }, error: null },
      meQuery: { isLoading: false, error: null },
      setupRequired: false,
      loginMutation: {} as PhoneShellProps["loginMutation"],
      signInServer: null,
      serverLoginMutation: {} as PhoneShellProps["serverLoginMutation"],
      ...overrides,
    };
  }

  function renderPhone(overrides: Partial<PhoneShellProps> = {}) {
    fakeApi({
      "GET /api/v1/discover/trending": () => json({ items: [], page: 1, total_pages: 1 }),
      "GET /api/v1/discover/popular-movies": () => json({ items: [], page: 1, total_pages: 1 }),
      "GET /api/v1/discover/popular-series": () => json({ items: [], page: 1, total_pages: 1 }),
      "GET /api/v1/discover/upcoming-movies": () => json({ items: [], page: 1, total_pages: 1 }),
      "GET /api/v1/discover/on-the-air": () => json({ items: [], page: 1, total_pages: 1 }),
    });
    return render(
      <MemoryRouter initialEntries={["/m/discover"]}>
        <QueryClientProvider client={client()}>
          <ThemeProvider>
            <SignOutContext value={state({ failures: 1 })}>
              <PhoneShell {...phoneProps(overrides)} />
            </SignOutContext>
          </ThemeProvider>
        </QueryClientProvider>
      </MemoryRouter>,
    );
  }

  it("shows once inside main in PhoneShell with a user", () => {
    renderPhone();

    const main = screen.getByRole("main");
    expect(within(main).getAllByText(MESSAGE)).toHaveLength(1);
    expect(within(main).getByRole("alert").textContent).toBe(MESSAGE);
    expect(within(main).getByRole("button", { name: "Try again" })).toBeTruthy();
  });

  it("does not show in PhoneShell without a user", () => {
    renderPhone({
      user: null,
      setupQuery: { isLoading: true, data: undefined, error: null },
      meQuery: { isLoading: true, error: null },
    });

    expect(screen.queryByText(MESSAGE)).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
  });
});
