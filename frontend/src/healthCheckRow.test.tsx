import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it } from "vitest";

import HealthCheckRow from "./system/HealthCheckRow";
import type { HealthCheckEntry, HealthCheckItem } from "./system/useHealthChecks";

function makeCheck(overrides: Partial<HealthCheckEntry> = {}): HealthCheckEntry {
  return {
    source: "indexers",
    name: "Indexers",
    description: "Checks that at least one is enabled.",
    status: "passed",
    detail: null,
    problems: [],
    ...overrides,
  };
}

function problem(overrides: Partial<HealthCheckItem> = {}): HealthCheckItem {
  return {
    source: "indexers",
    level: "error",
    message: "An indexer is failing.",
    fix: "Check the indexer.",
    ...overrides,
  };
}

function renderRow(check: HealthCheckEntry, isAdmin = true) {
  return render(
    <MemoryRouter>
      <ul className="system-health-list">
        <HealthCheckRow check={check} isAdmin={isAdmin} />
      </ul>
    </MemoryRouter>,
  );
}

afterEach(cleanup);

describe("HealthCheckRow", () => {
  it("passed shows the green check icon and screen-reader Passed text", () => {
    const { container } = renderRow(makeCheck({ status: "passed" }));
    expect(container.querySelector(".system-health-icon--passed")).not.toBeNull();
    expect(container.querySelector('path[d="M20 6 9 17l-5-5"]')).not.toBeNull();
    expect(container.querySelector('path[d="M5 12h14"]')).toBeNull();
    expect(screen.getByText("Passed").classList.contains("sr-only")).toBe(true);
    expect(screen.getByText("Indexers")).toBeTruthy();
    expect(screen.getByText("Checks that at least one is enabled.")).toBeTruthy();
    expect(container.querySelector("li")!.classList.contains("system-health-row--error")).toBe(
      false,
    );
  });

  it.each([
    ["not_set_up", "Not set up", "No address is saved."],
    ["not_needed", "Not needed", "Nobody has the Requester role."],
    ["not_checked", "Not checked", "There has been no contact with it yet."],
  ] as const)("grey status %s shows its label and detail, not Passed", (status, label, detail) => {
    const { container } = renderRow(makeCheck({ status, detail }));
    expect(screen.getByText(label)).toBeTruthy();
    expect(screen.getByText(detail)).toBeTruthy();
    expect(container.querySelector(`.system-health-icon--${status}`)).not.toBeNull();
    expect(container.querySelector('path[d="M5 12h14"]')).not.toBeNull();
    expect(container.querySelector('path[d="M20 6 9 17l-5-5"]')).toBeNull();
    expect(screen.queryByText("Passed")).toBeNull();
    expect(screen.queryByRole("link", { name: "Settings" })).toBeNull();
  });

  it("two problems of different levels show both tags, messages and fixes and one link", () => {
    const { container } = renderRow(
      makeCheck({
        status: "error",
        problems: [
          problem({ level: "error", message: "An indexer is failing.", fix: "Check the indexer." }),
          problem({
            level: "warning",
            message: "An indexer was paused.",
            fix: "Resume the indexer.",
          }),
        ],
      }),
    );
    expect(container.querySelector(".system-health-row--error")).not.toBeNull();
    expect(container.querySelectorAll(".system-health-problem").length).toBe(2);
    expect(screen.getByText("Error").classList.contains("issue-tag--error")).toBe(true);
    expect(screen.getByText("Warning").classList.contains("issue-tag--warning")).toBe(true);
    expect(screen.getByText("An indexer is failing.")).toBeTruthy();
    expect(screen.getByText("Check the indexer.")).toBeTruthy();
    expect(screen.getByText("An indexer was paused.")).toBeTruthy();
    expect(screen.getByText("Resume the indexer.")).toBeTruthy();
    const links = screen.getAllByRole("link", { name: "Settings" });
    expect(links).toHaveLength(1);
    expect(links[0].getAttribute("href")).toBe("/settings/indexers");
  });

  it("a to-do problem shows the neutral To do tag, not Error or Warning", () => {
    renderRow(
      makeCheck({
        status: "warning",
        problems: [
          problem({
            level: "warning",
            message: "No indexers are enabled.",
            fix: "Add or enable an indexer in Settings > Indexers.",
            todo: true,
          }),
        ],
      }),
    );
    expect(screen.getByText("To do").classList.contains("tag--neutral")).toBe(true);
    expect(screen.queryByText("Error")).toBeNull();
    expect(screen.queryByText("Warning")).toBeNull();
    expect(screen.getByText("No indexers are enabled.")).toBeTruthy();
  });

  it("a row whose problems are all to-do has no red background and uses the grey icon", () => {
    const { container } = renderRow(
      makeCheck({
        status: "error",
        problems: [
          problem({
            level: "error",
            message: "No TMDB API key is set, so adding and matching movies won't work.",
            fix: "Add your TMDB API key in Settings > Media > TMDB.",
            todo: true,
          }),
        ],
      }),
    );
    expect(container.querySelector("li")!.classList.contains("system-health-row--error")).toBe(
      false,
    );
    expect(container.querySelector(".system-health-icon--not_set_up")).not.toBeNull();
    expect(container.querySelector('path[d="M5 12h14"]')).not.toBeNull();
    expect(container.querySelector('path[d="M12 9v4"]')).toBeNull();
  });

  it("a row with one to-do and one real error keeps its red background and warning icon", () => {
    const { container } = renderRow(
      makeCheck({
        status: "error",
        problems: [
          problem({
            level: "warning",
            message: "No indexers are enabled.",
            fix: "Add or enable an indexer in Settings > Indexers.",
            todo: true,
          }),
          problem({
            level: "error",
            message: "An indexer is failing.",
            fix: "Check the indexer.",
          }),
        ],
      }),
    );
    expect(container.querySelector(".system-health-row--error")).not.toBeNull();
    expect(container.querySelector(".system-health-icon--error")).not.toBeNull();
    expect(container.querySelector('path[d="M12 9v4"]')).not.toBeNull();
    expect(screen.getByText("To do").classList.contains("tag--neutral")).toBe(true);
    expect(screen.getByText("Error").classList.contains("issue-tag--error")).toBe(true);
  });

  it("hides the Settings link when isAdmin is false", () => {
    renderRow(
      makeCheck({
        status: "warning",
        problems: [problem({ level: "warning" })],
      }),
      false,
    );
    expect(screen.queryByRole("link", { name: "Settings" })).toBeNull();
  });

  it.each([
    ["indexers", "/settings/indexers"],
    ["download_client", "/settings/download-client"],
    ["root_folders", "/settings/media"],
    ["hardlinks", "/settings/media"],
    ["media_server", "/settings/media-server"],
    ["tmdb", "/settings/media"],
    ["requests", "/settings/requests"],
    ["indexer_definitions", "/settings/indexers"],
    ["flaresolverr", "/settings/indexers"],
    ["definition_updates", "/settings/indexers"],
  ] as const)("source %s links to %s", (source, href) => {
    renderRow(
      makeCheck({
        source,
        status: "error",
        problems: [problem({ source })],
      }),
    );
    expect(screen.getByRole("link", { name: "Settings" }).getAttribute("href")).toBe(href);
  });
});
