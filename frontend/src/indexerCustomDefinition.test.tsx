import { afterEach, describe, expect, it, vi } from "vitest";
import { render, screen, cleanup, fireEvent, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fakeApi, json, noContent, type Handler } from "./test/fakeApi";
import CustomDefinitionDialog from "./indexers/CustomDefinitionDialog";

const LIST_PATH = "/api/v1/indexer-definitions/custom";

const items = [
  { file: "alpha", id: "alpha", name: "Alpha", error: null, shadows: true },
  { file: "zeta", id: "zeta", name: "Zeta", error: null, shadows: false },
  { file: "broken", id: null, name: null, error: "bad yaml", shadows: false },
];

afterEach(cleanup);

function renderDialog() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const onClose = vi.fn();
  const view = render(
    <QueryClientProvider client={client}>
      <CustomDefinitionDialog onClose={onClose} />
    </QueryClientProvider>,
  );
  return { ...view, client, onClose };
}

function stubList(extra: Record<string, Handler> = {}, listItems: unknown = items) {
  return fakeApi({
    [`GET ${LIST_PATH}`]: () => json({ items: listItems }),
    ...extra,
  });
}

const getCalls = (calls: { method: string; path: string }[]) =>
  calls.filter((c) => c.method === "GET" && c.path === LIST_PATH).length;

describe("CustomDefinitionDialog", () => {
  it("lists definitions with shadows tag and load errors", async () => {
    stubList();
    renderDialog();
    const dialog = await screen.findByRole("dialog");
    await screen.findByText("Alpha");
    const alphaRow = within(dialog).getByText("Alpha").closest("li") as HTMLElement;
    const zetaRow = within(dialog).getByText("Zeta").closest("li") as HTMLElement;
    const brokenRow = within(dialog)
      .getByText("This file doesn't load: bad yaml")
      .closest("li") as HTMLElement;

    expect(within(alphaRow).getByText("Replaces the catalogue version")).toBeTruthy();
    expect(within(zetaRow).queryByText("Replaces the catalogue version")).toBeNull();
    expect(within(brokenRow).getByText("This file doesn't load: bad yaml")).toBeTruthy();
    expect(within(alphaRow).getByText("alpha")).toBeTruthy();

    expect(brokenRow.textContent).not.toContain("broken broken");
    expect(brokenRow.textContent?.trim().startsWith("broken")).toBe(true);
    expect(within(brokenRow).queryByText("broken broken")).toBeNull();
  });

  it("pasting valid YAML adds it and refetches the list", async () => {
    const user = userEvent.setup();
    const { calls } = stubList({
      [`POST ${LIST_PATH}`]: () => json({ file: "eta", id: "eta", name: "Eta", custom: true }, 201),
    });
    renderDialog();
    const textarea = await screen.findByLabelText("Definition YAML");
    const yamlText = "id: eta\nname: Eta\nlinks:\n  - https://e.test/\n";
    fireEvent.change(textarea, { target: { value: yamlText } });
    await user.click(screen.getByRole("button", { name: "Add" }));

    expect(screen.getByText("Added Eta.")).toBeTruthy();
    await waitFor(() => expect(getCalls(calls)).toBeGreaterThanOrEqual(2));
    const posts = calls.filter((c) => c.method === "POST");
    expect(posts).toHaveLength(1);
    expect(posts[0].body).toEqual({ yaml: yamlText });
    expect((textarea as HTMLTextAreaElement).value).toBe("");
  });

  it("invalid YAML shows the field path in an alert", async () => {
    const user = userEvent.setup();
    stubList({
      [`POST ${LIST_PATH}`]: () =>
        json(
          { detail: "custom definition: caps.categorymappings.0.cat: Input should be a valid string" },
          422,
        ),
    });
    renderDialog();
    const textarea = await screen.findByLabelText("Definition YAML");
    fireEvent.change(textarea, { target: { value: "id: eta\n" } });
    await user.click(screen.getByRole("button", { name: "Add" }));

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Input should be a valid string");
    const code = alert.querySelector("code");
    expect(code?.textContent).toBe("caps.categorymappings.0.cat");
    expect(textarea.getAttribute("aria-invalid")).toBe("true");
    expect(textarea.getAttribute("aria-describedby")).toBe("custom-def-error");
    expect(alert.id).toBe("custom-def-error");
  });

  it("a YAML parse error with no path renders without a code element", async () => {
    const user = userEvent.setup();
    stubList({
      [`POST ${LIST_PATH}`]: () =>
        json(
          {
            detail:
              "custom definition: while parsing a block mapping\nexpected <block end>",
          },
          422,
        ),
    });
    renderDialog();
    const textarea = await screen.findByLabelText("Definition YAML");
    fireEvent.change(textarea, { target: { value: "id: eta\n" } });
    await user.click(screen.getByRole("button", { name: "Add" }));

    const alert = await screen.findByRole("alert");
    expect(alert.querySelector("code")).toBeNull();
    expect(alert.textContent).toContain("while parsing a block mapping");
    expect(alert.style.whiteSpace).toBe("pre-wrap");
  });

  it("URL mode posts the trimmed URL and shows a url field error", async () => {
    const user = userEvent.setup();
    const { calls } = stubList({
      [`POST ${LIST_PATH}`]: () => json({ detail: "url: HTTP 404" }, 422),
    });
    renderDialog();
    await screen.findByLabelText("Definition YAML");
    await user.click(screen.getByLabelText("From URL"));
    const input = screen.getByLabelText("Definition URL");
    await user.type(input, " https://x.test/eta.yml ");
    await user.click(screen.getByRole("button", { name: "Add" }));

    const posts = calls.filter((c) => c.method === "POST");
    expect(posts).toHaveLength(1);
    expect(posts[0].body).toEqual({ url: "https://x.test/eta.yml" });
    const alert = await screen.findByRole("alert");
    expect(alert.querySelector("code")?.textContent).toBe("url");
    expect(alert.textContent).toContain("HTTP 404");
    expect(input.getAttribute("aria-invalid")).toBe("true");

    fireEvent.change(input, { target: { value: "https://y.test/eta.yml" } });
    expect(screen.queryByRole("alert")).toBeNull();
    expect(input.getAttribute("aria-invalid")).toBeNull();
  });

  it("Add is disabled with an empty or whitespace-only field", async () => {
    const user = userEvent.setup();
    stubList();
    renderDialog();
    const textarea = await screen.findByLabelText("Definition YAML");
    const addButton = screen.getByRole("button", { name: "Add" }) as HTMLButtonElement;
    expect(addButton.disabled).toBe(true);

    fireEvent.change(textarea, { target: { value: "   \n  " } });
    expect(addButton.disabled).toBe(true);

    fireEvent.change(textarea, { target: { value: "id: eta\n" } });
    expect(addButton.disabled).toBe(false);

    await user.click(screen.getByLabelText("From URL"));
    expect((screen.getByRole("button", { name: "Add" }) as HTMLButtonElement).disabled).toBe(
      true,
    );
  });

  it("Edit loads the YAML into the textarea in Paste mode", async () => {
    const user = userEvent.setup();
    const { calls } = stubList({
      [`GET ${LIST_PATH}/zeta`]: () => json({ file: "zeta", yaml: "id: zeta\n" }),
    });
    renderDialog();
    await screen.findByText("Zeta");
    await user.click(screen.getByRole("button", { name: "Edit Zeta" }));

    await waitFor(() =>
      expect(
        (document.getElementById("custom-def-yaml") as HTMLTextAreaElement).value,
      ).toBe("id: zeta\n"),
    );
    expect(
      (screen.getByLabelText("Paste YAML") as HTMLInputElement).checked,
    ).toBe(true);
    expect(document.getElementById("custom-def-url")).toBeNull();
    expect(
      calls.some((c) => c.method === "GET" && c.path === `${LIST_PATH}/zeta`),
    ).toBe(true);
  });

  it("Delete is a two-step confirm inside the row", async () => {
    const user = userEvent.setup();
    const { calls } = stubList({
      [`DELETE ${LIST_PATH}/zeta`]: () => noContent(),
    });
    renderDialog();
    await screen.findByText("Zeta");

    await user.click(screen.getByRole("button", { name: "Delete Zeta" }));
    expect(screen.getByText("Delete Zeta?")).toBeTruthy();
    const zetaRow = screen.getByText("Delete Zeta?").closest("li") as HTMLElement;
    expect(zetaRow.textContent).toContain("zeta Delete Zeta?");
    expect(calls.filter((c) => c.method === "DELETE")).toHaveLength(0);

    await user.click(screen.getByRole("button", { name: "Cancel delete Zeta" }));
    expect(calls.filter((c) => c.method === "DELETE")).toHaveLength(0);
    expect(screen.queryByText("Delete Zeta?")).toBeNull();

    await user.click(screen.getByRole("button", { name: "Delete Zeta" }));
    await user.click(screen.getByRole("button", { name: "Confirm delete Zeta" }));

    const deletes = calls.filter(
      (c) => c.method === "DELETE" && c.path === `${LIST_PATH}/zeta`,
    );
    expect(deletes).toHaveLength(1);
    await waitFor(() => expect(getCalls(calls)).toBeGreaterThanOrEqual(2));
  });

  it("an empty list and a failed list load both render correctly", async () => {
    const user = userEvent.setup();
    const empty = stubList({}, []);
    const { unmount } = renderDialog();
    expect(await screen.findByText("No custom definitions yet.")).toBeTruthy();
    unmount();
    cleanup();

    const failed = fakeApi({
      [`GET ${LIST_PATH}`]: () => json({ detail: "boom" }, 500),
    });
    renderDialog();
    expect(
      await screen.findByText("Couldn't load your custom definitions."),
    ).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(getCalls(failed.calls)).toBe(2));
  });

  it("Close, Escape and overlay clicks close, inner clicks do not", async () => {
    const user = userEvent.setup();
    stubList();
    const { onClose, container } = renderDialog();
    await screen.findByText("Alpha");
    await user.click(screen.getByRole("button", { name: "Close" }));
    expect(onClose).toHaveBeenCalledTimes(1);

    const dialog = container.querySelector(".remove-dialog") as HTMLElement;
    const overlay = container.querySelector(".remove-dialog-overlay") as HTMLElement;
    fireEvent.click(dialog);
    expect(onClose).toHaveBeenCalledTimes(1);

    fireEvent.keyDown(document, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(2);

    fireEvent.click(overlay);
    expect(onClose).toHaveBeenCalledTimes(3);
  });

  it("editing the field clears the stale error and aria-invalid", async () => {
    const user = userEvent.setup();
    stubList({
      [`POST ${LIST_PATH}`]: () =>
        json(
          { detail: "custom definition: caps.categorymappings.0.cat: Input should be a valid string" },
          422,
        ),
    });
    renderDialog();
    const textarea = await screen.findByLabelText("Definition YAML");
    fireEvent.change(textarea, { target: { value: "id: eta\n" } });
    await user.click(screen.getByRole("button", { name: "Add" }));

    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(textarea.getAttribute("aria-invalid")).toBe("true");

    fireEvent.change(textarea, { target: { value: "id: eta\nname: Eta\n" } });
    expect(screen.queryByRole("alert")).toBeNull();
    expect(textarea.getAttribute("aria-invalid")).toBeNull();
    expect(textarea.getAttribute("aria-describedby")).toBeNull();
  });

  it("switching the source clears the added message", async () => {
    const user = userEvent.setup();
    stubList({
      [`POST ${LIST_PATH}`]: () => json({ file: "eta", id: "eta", name: "Eta", custom: true }, 201),
    });
    renderDialog();
    const textarea = await screen.findByLabelText("Definition YAML");
    fireEvent.change(textarea, { target: { value: "id: eta\n" } });
    await user.click(screen.getByRole("button", { name: "Add" }));
    expect(await screen.findByText("Added Eta.")).toBeTruthy();

    await user.click(screen.getByLabelText("From URL"));
    expect(screen.queryByText("Added Eta.")).toBeNull();

    await user.click(screen.getByLabelText("Paste YAML"));
    expect(screen.queryByText("Added Eta.")).toBeNull();
  });

  it("a failed delete shows the error in the list, not as a field error", async () => {
    const user = userEvent.setup();
    stubList({
      [`DELETE ${LIST_PATH}/zeta`]: () => json({ detail: "locked" }, 500),
    });
    renderDialog();
    await screen.findByText("Zeta");
    await user.click(screen.getByRole("button", { name: "Delete Zeta" }));
    await user.click(screen.getByRole("button", { name: "Confirm delete Zeta" }));

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("locked");
    expect(alert.className).toBe("panel-error");
    expect(alert.closest("section")).not.toBeNull();
    const listRegion = screen.getByRole("region");
    expect(within(listRegion).getByText(/locked/)).toBeTruthy();

    const textarea = screen.getByLabelText("Definition YAML");
    expect(textarea.getAttribute("aria-invalid")).toBeNull();
    expect(textarea.getAttribute("aria-describedby")).toBeNull();
  });

  it("a failed edit shows the error in the list, not as a field error", async () => {
    const user = userEvent.setup();
    stubList({
      [`GET ${LIST_PATH}/zeta`]: () => json({ detail: "locked" }, 500),
    });
    renderDialog();
    await screen.findByText("Zeta");
    await user.click(screen.getByRole("button", { name: "Edit Zeta" }));

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("locked");
    expect(alert.closest("section")).not.toBeNull();
    const textarea = screen.getByLabelText("Definition YAML");
    expect(textarea.getAttribute("aria-invalid")).toBeNull();
    expect(textarea.getAttribute("aria-describedby")).toBeNull();
  });

  it("Edit switches From URL mode back to Paste with the YAML loaded", async () => {
    const user = userEvent.setup();
    stubList({
      [`GET ${LIST_PATH}/zeta`]: () => json({ file: "zeta", yaml: "id: zeta\n" }),
    });
    renderDialog();
    await screen.findByText("Zeta");
    await user.click(screen.getByLabelText("From URL"));
    expect(screen.queryByLabelText("Definition YAML")).toBeNull();

    await user.click(screen.getByRole("button", { name: "Edit Zeta" }));
    const textarea = await screen.findByLabelText("Definition YAML");
    await waitFor(() => expect((textarea as HTMLTextAreaElement).value).toBe("id: zeta\n"));
    expect(screen.queryByLabelText("Definition URL")).toBeNull();
  });

  it("Add and Delete invalidate the indexer definitions query", async () => {
    const user = userEvent.setup();
    stubList({
      [`POST ${LIST_PATH}`]: () => json({ file: "eta", id: "eta", name: "Eta", custom: true }, 201),
      [`DELETE ${LIST_PATH}/zeta`]: () => noContent(),
    });
    const { client } = renderDialog();
    const invalidate = vi.spyOn(client, "invalidateQueries");
    const textarea = await screen.findByLabelText("Definition YAML");
    fireEvent.change(textarea, { target: { value: "id: eta\n" } });
    await user.click(screen.getByRole("button", { name: "Add" }));
    await waitFor(() =>
      expect(invalidate).toHaveBeenCalledWith({ queryKey: ["indexer-definitions"] }),
    );

    await user.click(screen.getByRole("button", { name: "Delete Zeta" }));
    await user.click(screen.getByRole("button", { name: "Confirm delete Zeta" }));
    await waitFor(() => {
      const indexerCalls = invalidate.mock.calls.filter(
        (args) => JSON.stringify(args[0]?.queryKey) === JSON.stringify(["indexer-definitions"]),
      );
      expect(indexerCalls.length).toBeGreaterThanOrEqual(2);
    });
  });

  it("the delete confirm shows only in the row that was clicked", async () => {
    const user = userEvent.setup();
    stubList();
    renderDialog();
    await screen.findByText("Alpha");
    const alphaRow = screen.getByText("Alpha").closest("li") as HTMLElement;
    const brokenRow = screen
      .getByText("This file doesn't load: bad yaml")
      .closest("li") as HTMLElement;

    await user.click(screen.getByRole("button", { name: "Delete Zeta" }));
    expect(screen.getByText("Delete Zeta?")).toBeTruthy();
    expect(within(alphaRow).queryByText("Delete Alpha?")).toBeNull();
    expect(within(brokenRow).queryByText("Delete broken?")).toBeNull();
    expect(within(alphaRow).getByRole("button", { name: "Edit Alpha" })).toBeTruthy();
  });

  it("the Add button reads Adding… and disables while the POST is pending", async () => {
    const user = userEvent.setup();
    let resolvePost!: (response: Response) => void;
    const pending = new Promise<Response>((resolve) => {
      resolvePost = resolve;
    });
    stubList({ [`POST ${LIST_PATH}`]: () => pending });
    renderDialog();
    const textarea = await screen.findByLabelText("Definition YAML");
    fireEvent.change(textarea, { target: { value: "id: eta\n" } });
    await user.click(screen.getByRole("button", { name: "Add" }));

    const adding = (await screen.findByRole("button", { name: "Adding…" })) as HTMLButtonElement;
    expect(adding.disabled).toBe(true);
    expect(screen.queryByRole("button", { name: "Add" })).toBeNull();

    resolvePost(json({ file: "eta", id: "eta", name: "Eta", custom: true }, 201));
    await waitFor(() => expect(screen.getByText("Added Eta.")).toBeTruthy());
  });

  it("file names with spaces are URL-encoded in Edit and Delete requests", async () => {
    const user = userEvent.setup();
    const spaced = [
      { file: "a b", id: "a b", name: "A B", error: null, shadows: false },
    ];
    const { fetchMock, calls } = stubList(
      {
        [`GET ${LIST_PATH}/a%20b`]: () => json({ file: "a b", yaml: "id: ab\n" }),
        [`DELETE ${LIST_PATH}/a%20b`]: () => noContent(),
      },
      spaced,
    );
    renderDialog();
    await screen.findByText("A B");

    await user.click(screen.getByRole("button", { name: "Edit A B" }));
    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some(
          (c) => String(c[0]) === `${LIST_PATH}/a%20b`,
        ),
      ).toBe(true),
    );
    expect(
      fetchMock.mock.calls.some((c) => String(c[0]) === `${LIST_PATH}/a b`),
    ).toBe(false);

    await user.click(screen.getByRole("button", { name: "Delete A B" }));
    await user.click(screen.getByRole("button", { name: "Confirm delete A B" }));
    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some(
          (c) => String(c[0]) === `${LIST_PATH}/a%20b` &&
            (c[1]?.method ?? "GET").toUpperCase() === "DELETE",
        ),
      ).toBe(true),
    );
    expect(
      fetchMock.mock.calls.some(
        (c) => String(c[0]) === `${LIST_PATH}/a b` &&
          (c[1]?.method ?? "GET").toUpperCase() === "DELETE",
      ),
    ).toBe(false);
    expect(
      calls.some((c) => c.method === "DELETE" && c.path === `${LIST_PATH}/a%20b`),
    ).toBe(true);
  });
});
