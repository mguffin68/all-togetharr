import { afterEach, describe, expect, it, vi } from "vitest";
import { render, screen, cleanup, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fakeApi, json, type Handler } from "./test/fakeApi";
import IndexerEditDialog from "./indexers/IndexerEditDialog";

const definitionFixture = {
  file: "demo",
  id: "demo",
  name: "Demo",
  description: "",
  type: "private",
  language: "en-US",
  links: ["https://a.example/"],
  custom: false,
  settings: [
    { name: "username", type: "text", label: "Username", default: null, options: null },
    { name: "password", type: "password", label: "Password", default: null, options: null },
  ],
  caps: {
    categories: [{ id: "1", cat: "Movies", desc: "", newznab: 2000 }],
    modes: ["search"],
  },
};

const savedIndexer = {
  id: 7,
  name: "My Demo",
  kind: "cardigann",
  definition_file: "demo",
  url: "https://a.example/",
  categories: [2000],
  priority: 10,
  enabled: true,
  query_limit_per_day: null,
  grab_limit_per_day: null,
  settings: [
    { name: "username", secret: false, has_value: true, value: "bob" },
    { name: "password", secret: true, has_value: true, value: null },
  ],
};

afterEach(cleanup);

function renderDialog(indexerId = 7) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const onSaved = vi.fn();
  const onClose = vi.fn();
  const view = render(
    <QueryClientProvider client={client}>
      <IndexerEditDialog
        indexerId={indexerId}
        onSaved={onSaved}
        onClose={onClose}
      />
    </QueryClientProvider>,
  );
  return { ...view, client, onSaved, onClose };
}

function stubLoaded(extra: Record<string, Handler> = {}, saved: unknown = savedIndexer) {
  return fakeApi({
    "GET /api/v1/indexers/7": () => json(saved),
    "GET /api/v1/indexer-definitions/demo": () => json(definitionFixture),
    ...extra,
  });
}

describe("IndexerEditDialog", () => {
  it("shows a skeleton while the indexer request is pending", () => {
    fakeApi({ "GET /api/v1/indexers/7": () => new Promise<Response>(() => {}) });
    const { container } = renderDialog();
    expect(container.querySelector('[aria-busy="true"]')).toBeTruthy();
    expect(container.querySelector(".skeleton")).toBeTruthy();
  });

  it("loads the saved indexer and edits it with the definition form", async () => {
    const { calls } = stubLoaded();
    renderDialog();
    expect(
      await screen.findByRole("heading", { name: "Edit My Demo" }),
    ).toBeTruthy();
    expect(
      (document.getElementById("idx-name") as HTMLInputElement).value,
    ).toBe("My Demo");
    expect(
      (document.getElementById("idx-setting-username") as HTMLInputElement).value,
    ).toBe("bob");
    expect(
      calls.some(
        (c) => c.method === "GET" && c.path === "/api/v1/indexer-definitions/demo",
      ),
    ).toBe(true);
  });

  it("saves with PUT to /api/v1/indexers/7 and calls onSaved once", async () => {
    const user = userEvent.setup();
    const { calls } = stubLoaded({
      "PUT /api/v1/indexers/7": () => json(savedIndexer),
    });
    const { onSaved, client } = renderDialog();
    const invalidate = vi.spyOn(client, "invalidateQueries");
    await screen.findByRole("heading", { name: "Edit My Demo" });
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(onSaved).toHaveBeenCalledTimes(1));
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ["indexers"] });
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ["indexer", 7] });
    const savedCall = onSaved.mock.invocationCallOrder[0];
    expect(
      invalidate.mock.invocationCallOrder.every((o) => o < savedCall),
    ).toBe(true);
    expect(
      calls.some(
        (c) => c.method === "PUT" && c.path === "/api/v1/indexers/7",
      ),
    ).toBe(true);
  });

  it("Cancel calls onClose", async () => {
    const user = userEvent.setup();
    stubLoaded();
    const { onClose } = renderDialog();
    await screen.findByRole("heading", { name: "Edit My Demo" });
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("shows the 404 message, retries and closes", async () => {
    const user = userEvent.setup();
    const { calls } = fakeApi({
      "GET /api/v1/indexers/7": () => json({ detail: "Indexer not found" }, 404),
    });
    const { onClose, container } = renderDialog();
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe("Indexer not found");
    const errorBody = container.querySelector(
      "section.panel.settings-panel > .panel-body",
    );
    expect(errorBody).not.toBeNull();
    expect(errorBody?.contains(alert)).toBe(true);
    expect(
      screen.getByRole("heading", { name: "Edit indexer" }),
    ).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Retry" }));
    await screen.findByText("Indexer not found");
    expect(
      calls.filter(
        (c) => c.method === "GET" && c.path === "/api/v1/indexers/7",
      ).length,
    ).toBe(2);
    await user.click(await screen.findByRole("button", { name: "Close" }));
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("torznab indexers get the custom-Torznab help text and no definition fetch", async () => {
    const torznab = {
      ...savedIndexer,
      name: "My Torznab",
      kind: "torznab",
      definition_file: null,
    };
    const { calls } = fakeApi({ "GET /api/v1/indexers/7": () => json(torznab) });
    const { onClose, container } = renderDialog();
    expect(
      await screen.findByRole("heading", { name: "Edit My Torznab" }),
    ).toBeTruthy();
    expect(
      screen.getByText(/This is a custom Torznab indexer\./),
    ).toBeTruthy();
    expect(
      calls.filter((c) => c.path.startsWith("/api/v1/indexer-definitions/")).length,
    ).toBe(0);
    const help = screen.getByText(/This is a custom Torznab indexer\./);
    const body = container.querySelector(
      "section.panel.settings-panel > .panel-body",
    );
    expect(body).not.toBeNull();
    expect(body?.contains(help)).toBe(true);
    const close = screen.getByRole("button", { name: "Close" });
    expect(body?.contains(close)).toBe(true);
    const user = userEvent.setup();
    await user.click(close);
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});
