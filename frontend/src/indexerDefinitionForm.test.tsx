import { afterEach, describe, expect, it, vi } from "vitest";
import { render, screen, cleanup, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fakeApi, json, type Handler } from "./test/fakeApi";
import IndexerDefinitionForm from "./indexers/IndexerDefinitionForm";

const fixture = {
  file: "demo",
  id: "demo",
  name: "Demo",
  description: "A demo definition",
  type: "cardigann",
  language: "en",
  links: ["https://a.example/", "https://b.example/"],
  custom: false,
  settings: [
    { name: "username", type: "text", label: "Username", default: null, options: null },
    { name: "password", type: "password", label: "Password", default: null, options: null },
    { name: "freeleech", type: "checkbox", label: "Freeleech only", default: false, options: null },
    {
      name: "sort",
      type: "select",
      label: "Sort",
      default: "bogus",
      options: { time: "Created", size: "Size" },
    },
    {
      name: "info_x",
      type: "info",
      label: "About",
      default: "Line one<br>Line &amp; two<script>alert(1)</script>",
      options: null,
    },
  ],
  caps: {
    categories: [
      { id: "1", cat: "Movies/UHD", desc: "", newznab: 2045 },
      { id: "2", cat: "TV", desc: "", newznab: 5000 },
      { id: "3", cat: "Movies/UHD", desc: "dup", newznab: 2045 },
      { id: "4", cat: "Weird", desc: "", newznab: null },
    ],
    modes: ["search"],
  },
};

const createdIndexer = { id: 7, name: "Demo", kind: "cardigann" };

afterEach(cleanup);

function renderForm(
  definition: unknown = fixture,
  props: Partial<{
    file: string;
    onSaved: (i: unknown) => void;
    onCancel: () => void;
    indexer?: unknown;
  }> = {},
) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const onSaved = vi.fn();
  const onCancel = vi.fn();
  const view = render(
    <QueryClientProvider client={client}>
      <IndexerDefinitionForm
        file={props.file ?? "demo"}
        onSaved={props.onSaved ?? onSaved}
        onCancel={props.onCancel ?? onCancel}
        {...(props.indexer === undefined
          ? {}
          : { indexer: props.indexer as never })}
      />
    </QueryClientProvider>,
  );
  return { ...view, onSaved, onCancel };
}

function stubDefinition(definition: unknown = fixture, extra: Record<string, Handler> = {}) {
  return fakeApi({
    "GET /api/v1/indexer-definitions/demo": () => json(definition),
    ...extra,
  });
}

describe("IndexerDefinitionForm", () => {
  it("renders text, password, unchecked checkbox and select with fallback default", async () => {
    stubDefinition();
    renderForm();
    await screen.findByLabelText("Username");

    const username = screen.getByLabelText("Username") as HTMLInputElement;
    expect(username.type).toBe("text");

    const password = screen.getByLabelText("Password") as HTMLInputElement;
    expect(password.type).toBe("password");
    expect(password.getAttribute("autocomplete")).toBe("off");

    const freeleech = screen.getByLabelText("Freeleech only") as HTMLInputElement;
    expect(freeleech.type).toBe("checkbox");
    expect(freeleech.checked).toBe(false);

    const sort = screen.getByLabelText("Sort") as HTMLSelectElement;
    expect(sort.value).toBe("time");
    expect(sort.options).toHaveLength(2);
    expect(Array.from(sort.options).map((o) => o.textContent)).toEqual(["Created", "Size"]);
  });

  it("shows sanitized info text without script elements", async () => {
    stubDefinition();
    const { container } = renderForm();
    await screen.findByLabelText("Username");

    expect(container.querySelector("script")).toBeNull();
    expect(container.textContent).toContain("Line one");
    expect(container.textContent).toContain("Line & two");
    // alert(1) may only appear as plain text, never as an element.
    expect(container.textContent).not.toContain("<script>");
  });

  it("renders the info heading on its own line, distinct from the body", async () => {
    stubDefinition();
    renderForm();
    await screen.findByLabelText("Username");

    const info = document.getElementById("idx-setting-info_x") as HTMLElement;
    const text = info.textContent ?? "";
    expect(text).not.toContain("AboutLine");
    const lines = text.split("\n");
    expect(lines[0]).toBe("About");
    const heading = info.querySelector("strong");
    expect(heading?.textContent).toBe("About");
    expect(heading?.nextElementSibling?.tagName).toBe("BR");
  });

  it("shows a URL select with multiple links, and none with a single link", async () => {
    stubDefinition();
    const { unmount } = renderForm();
    await screen.findByLabelText("Username");
    const urlSelect = document.getElementById("idx-url") as HTMLSelectElement;
    expect(urlSelect).toBeTruthy();
    expect(Array.from(urlSelect.options).map((o) => o.value)).toEqual([
      "https://a.example/",
      "https://b.example/",
    ]);
    unmount();
    cleanup();

    const single = {
      ...fixture,
      links: ["https://a.example/"],
    };
    const { calls } = stubDefinition(single, {
      "POST /api/v1/indexers": () => json(createdIndexer, 201),
    });
    const user = userEvent.setup();
    renderForm(single);
    await screen.findByLabelText("Username");
    expect(document.getElementById("idx-url")).toBeNull();
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/api/v1/indexers")).toBe(true));
    const saveCall = calls.find((c) => c.method === "POST" && c.path === "/api/v1/indexers");
    expect((saveCall?.body as Record<string, unknown>).url).toBe("https://a.example/");
  });

  it("renders exactly the distinct non-null category checkboxes, checked", async () => {
    stubDefinition();
    renderForm();
    await screen.findByLabelText("Username");
    const movies = screen.getByLabelText("Movies/UHD (2045)") as HTMLInputElement;
    const tv = screen.getByLabelText("TV (5000)") as HTMLInputElement;
    expect(movies.checked).toBe(true);
    expect(tv.checked).toBe(true);
    expect(document.querySelectorAll('input[id^="idx-cat-"]')).toHaveLength(2);
  });

  it("saves the exact body and calls onSaved", async () => {
    const { calls } = stubDefinition(fixture, {
      "POST /api/v1/indexers": () => json(createdIndexer, 201),
    });
    const user = userEvent.setup();
    const { onSaved } = renderForm();
    await screen.findByLabelText("Username");

    await user.type(screen.getByLabelText("Username"), "bob");
    await user.type(screen.getByLabelText("Password"), "s3cret");
    await user.selectOptions(document.getElementById("idx-url") as HTMLSelectElement, "https://b.example/");
    await user.click(screen.getByLabelText("TV (5000)"));
    await user.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/api/v1/indexers")).toBe(true));
    const saveCall = calls.find((c) => c.method === "POST" && c.path === "/api/v1/indexers");
    expect(saveCall?.body).toEqual({
      name: "Demo",
      kind: "cardigann",
      definition_file: "demo",
      url: "https://b.example/",
      settings: { username: "bob", password: "s3cret", freeleech: "false", sort: "time" },
      categories: [2045],
      priority: 25,
      enabled: true,
      query_limit_per_day: null,
      grab_limit_per_day: null,
    });
    await waitFor(() => expect(onSaved).toHaveBeenCalledWith(createdIndexer));
  });

  it("disables Save and shows errors for invalid name, priority and categories", async () => {
    stubDefinition();
    const user = userEvent.setup();
    renderForm();
    await screen.findByLabelText("Username");

    await user.clear(screen.getByLabelText("Name"));
    expect((screen.getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText("Name is required.")).toBeTruthy();

    await user.type(screen.getByLabelText("Name"), "Demo");
    await user.clear(document.getElementById("idx-priority") as HTMLInputElement);
    await user.type(document.getElementById("idx-priority") as HTMLInputElement, "0");
    expect(screen.getByText("Priority must be 1 to 50.")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled).toBe(true);

    await user.clear(document.getElementById("idx-priority") as HTMLInputElement);
    await user.type(document.getElementById("idx-priority") as HTMLInputElement, "25");
    await user.click(screen.getByLabelText("Movies/UHD (2045)"));
    await user.click(screen.getByLabelText("TV (5000)"));
    expect(screen.getByText("Pick at least one category.")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("shows a successful test result without leaking setting values", async () => {
    stubDefinition(fixture, {
      "POST /api/v1/indexers/test": () =>
        json({
          ok: true,
          login_ok: true,
          modes: ["search", "tv-search"],
          categories: [2045, 5000],
          result_count: 4,
          sample: ["A", "B", "C", "D"],
          error_kind: null,
          detail: null,
          captcha: null,
        }),
    });
    const user = userEvent.setup();
    renderForm();
    await screen.findByLabelText("Username");
    await user.type(screen.getByLabelText("Password"), "s3cret");
    await user.click(screen.getByRole("button", { name: "Test" }));

    await screen.findByText("Login: ok");
    expect(screen.getByText("Modes: search, tv-search")).toBeTruthy();
    expect(screen.getByText("Categories: 2")).toBeTruthy();
    expect(document.querySelectorAll("ul li")).toHaveLength(3);

    const resultEl = screen.getByRole("status");
    expect(resultEl.textContent).not.toContain("s3cret");
    expect(within(resultEl).getByText("Test passed").closest(".tag")?.className).toContain("tag--ok");
    expect(within(resultEl).getByText("Login: ok")).toBeTruthy();
    expect(within(resultEl).getByText("Sample results")).toBeTruthy();
    expect(resultEl.className).not.toContain("help-text");
  });

  it("saves the indexer exactly once per Save click", async () => {
    const { calls } = stubDefinition(fixture, {
      "POST /api/v1/indexers": () => json(createdIndexer, 201),
    });
    const user = userEvent.setup();
    renderForm();
    await screen.findByLabelText("Username");

    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(calls.some((c) => c.method === "POST" && c.path === "/api/v1/indexers")).toBe(true),
    );
    expect(
      calls.filter((c) => c.method === "POST" && c.path === "/api/v1/indexers"),
    ).toHaveLength(1);
  });

  it("shows a failed test detail and the captcha line", async () => {
    stubDefinition(fixture, {
      "POST /api/v1/indexers/test": () =>
        json({
          ok: false,
          login_ok: false,
          modes: null,
          categories: null,
          result_count: null,
          sample: null,
          error_kind: "login_failed",
          detail: "login failed",
          captcha: { kind: "recaptcha" },
        }),
    });
    const user = userEvent.setup();
    renderForm();
    await screen.findByLabelText("Username");
    await user.click(screen.getByRole("button", { name: "Test" }));

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("login failed");
    // The error kind is not captcha_required, so no dialog opens.
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("maps a settings.<field> server error onto the field and clears it on edit", async () => {
    stubDefinition(fixture, {
      "POST /api/v1/indexers": () => json({ detail: "settings.username: must be filled" }, 422),
    });
    const user = userEvent.setup();
    renderForm();
    await screen.findByLabelText("Username");
    await user.click(screen.getByRole("button", { name: "Save" }));

    await screen.findByText("must be filled");
    const username = document.getElementById("idx-setting-username") as HTMLInputElement;
    expect(username.getAttribute("aria-invalid")).toBe("true");
    const errEl = document.getElementById("idx-setting-username-error");
    expect(errEl?.textContent).toContain("must be filled");

    await user.type(username, "bob");
    await waitFor(() =>
      expect(document.getElementById("idx-setting-username-error")).toBeNull(),
    );
  });

  it("shows a 409 name conflict on idx-name", async () => {
    stubDefinition(fixture, {
      "POST /api/v1/indexers": () => json({ detail: "Indexer name already exists" }, 409),
    });
    const user = userEvent.setup();
    renderForm();
    await screen.findByLabelText("Username");
    await user.click(screen.getByRole("button", { name: "Save" }));

    await screen.findByText("Indexer name already exists");
    const errEl = document.getElementById("idx-name-error");
    expect(errEl?.textContent).toContain("Indexer name already exists");
    expect(errEl?.getAttribute("role")).toBe("alert");
  });

  it("shows a general error when the server rejects the url of a single-link definition", async () => {
    const single = { ...fixture, links: ["https://a.example/"] };
    stubDefinition(single, {
      "POST /api/v1/indexers": () =>
        json({ detail: "url: not one of the definition's links" }, 422),
    });
    const user = userEvent.setup();
    renderForm();
    await screen.findByLabelText("Username");
    expect(document.getElementById("idx-url")).toBeNull();

    await user.click(screen.getByRole("button", { name: "Save" }));

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("url: not one of the definition's links");
    expect(document.getElementById("idx-url-error")).toBeNull();
  });

  it("shows a general error when the server rejects an info setting", async () => {
    stubDefinition(fixture, {
      "POST /api/v1/indexers": () =>
        json({ detail: "settings.info_x: bad info" }, 422),
    });
    const user = userEvent.setup();
    renderForm();
    await screen.findByLabelText("Username");

    await user.click(screen.getByRole("button", { name: "Save" }));

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("settings.info_x: bad info");
    expect(document.getElementById("idx-setting-info_x-error")).toBeNull();
  });

  it("points category checkboxes at the rendered categories error paragraph", async () => {
    stubDefinition(fixture, {
      "POST /api/v1/indexers": () => json({ detail: "categories: bad cats" }, 422),
    });
    const user = userEvent.setup();
    renderForm();
    await screen.findByLabelText("Username");

    await user.click(screen.getByRole("button", { name: "Save" }));

    await screen.findByText("bad cats");
    const cb = screen.getByLabelText("Movies/UHD (2045)") as HTMLInputElement;
    const describedBy = cb.getAttribute("aria-describedby");
    expect(describedBy).toBeTruthy();
    const errEl = document.getElementById(describedBy ?? "");
    expect(errEl).toBeTruthy();
    expect(errEl?.textContent).toContain("bad cats");
  });

  it("fetches FlareSolverr status only for definitions with info_flaresolverr", async () => {
    const withFlare = {
      ...fixture,
      settings: [
        ...fixture.settings,
        { name: "info_flaresolverr", type: "info_flaresolverr", label: "FlareSolverr", default: "Use <b>FlareSolverr</b>", options: null },
      ],
    };
    const { calls } = stubDefinition(withFlare, {
      "GET /api/v1/settings/indexers.flaresolverr_url": () =>
        json({ key: "indexers.flaresolverr_url", value: "", secret: null, is_set: false }),
    });
    renderForm(withFlare);
    await screen.findByText("FlareSolverr is not configured. Set it in Settings > Indexers.");
    expect(calls.some((c) => c.path === "/api/v1/settings/indexers.flaresolverr_url")).toBe(true);

    cleanup();

    const { calls: calls2 } = stubDefinition();
    renderForm();
    await screen.findByLabelText("Username");
    expect(calls2.every((c) => !c.path.startsWith("/api/v1/settings/"))).toBe(true);
  });
});

const savedFixture = {
  id: 7,
  name: "My Demo",
  kind: "cardigann",
  definition_file: "demo",
  url: "https://b.example/",
  categories: [5000],
  priority: 10,
  enabled: false,
  query_limit_per_day: 100,
  grab_limit_per_day: null,
  settings: [
    { name: "username", secret: false, has_value: true, value: "bob" },
    { name: "password", secret: true, has_value: true, value: null },
    { name: "freeleech", secret: false, has_value: true, value: "true" },
    { name: "sort", secret: false, has_value: true, value: "size" },
  ],
};

const updatedIndexer = { ...savedFixture, name: "My Demo" };

function stubEdit(extra: Record<string, Handler> = {}) {
  return stubDefinition(fixture, {
    "PUT /api/v1/indexers/7": () => json(updatedIndexer),
    "POST /api/v1/indexers/7/test": () =>
      json({
        ok: true,
        login_ok: true,
        modes: null,
        categories: null,
        result_count: null,
        sample: null,
        error_kind: null,
        detail: null,
        captcha: null,
      }),
    ...extra,
  });
}

describe("IndexerDefinitionForm edit mode", () => {
  it("initialises every field from the saved indexer", async () => {
    stubEdit();
    renderForm(fixture, { indexer: savedFixture });
    await screen.findByLabelText("Username");

    expect(screen.getByRole("heading", { level: 2, name: "Edit My Demo" })).toBeTruthy();
    expect((screen.getByLabelText("Name") as HTMLInputElement).value).toBe("My Demo");
    expect((document.getElementById("idx-url") as HTMLSelectElement).value).toBe("https://b.example/");
    expect((screen.getByLabelText("Username") as HTMLInputElement).value).toBe("bob");
    expect((screen.getByLabelText("Freeleech only") as HTMLInputElement).checked).toBe(true);
    expect((screen.getByLabelText("Sort") as HTMLSelectElement).value).toBe("size");
    expect((document.getElementById("idx-priority") as HTMLInputElement).value).toBe("10");
    expect((document.getElementById("idx-enabled") as HTMLInputElement).checked).toBe(false);
    expect((document.getElementById("idx-query-limit") as HTMLInputElement).value).toBe("100");
    expect((document.getElementById("idx-grab-limit") as HTMLInputElement).value).toBe("");
    expect((screen.getByLabelText("TV (5000)") as HTMLInputElement).checked).toBe(true);
    expect((screen.getByLabelText("Movies/UHD (2045)") as HTMLInputElement).checked).toBe(false);
  });

  it("shows a secret as Set/Not set with a Replace control and no input", async () => {
    stubEdit();
    renderForm(fixture, { indexer: savedFixture });
    await screen.findByLabelText("Username");

    expect(document.getElementById("idx-setting-password")).toBeNull();
    expect(document.getElementById("idx-setting-password-state")?.textContent).toBe("Set");
    expect(screen.getByRole("button", { name: "Replace Password" })).toBeTruthy();
  });

  it("saves via PUT without a password key when the secret is untouched", async () => {
    const { calls } = stubEdit();
    const user = userEvent.setup();
    const { onSaved } = renderForm(fixture, { indexer: savedFixture });
    await screen.findByLabelText("Username");

    await user.clear(screen.getByLabelText("Username"));
    await user.type(screen.getByLabelText("Username"), "alice");
    await user.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() =>
      expect(calls.some((c) => c.method === "PUT" && c.path === "/api/v1/indexers/7")).toBe(true),
    );
    const putCall = calls.find((c) => c.method === "PUT" && c.path === "/api/v1/indexers/7");
    expect(putCall?.body).toEqual({
      name: "My Demo",
      url: "https://b.example/",
      settings: { username: "alice", freeleech: "true", sort: "size" },
      categories: [5000],
      priority: 10,
      enabled: false,
      query_limit_per_day: 100,
      grab_limit_per_day: null,
    });
    expect((putCall?.body as Record<string, Record<string, unknown>>).settings).
      not.toHaveProperty("password");
    await waitFor(() => expect(onSaved).toHaveBeenCalledWith(updatedIndexer));
  });

  it("sends the typed secret when Replace is open", async () => {
    const { calls } = stubEdit();
    const user = userEvent.setup();
    renderForm(fixture, { indexer: savedFixture });
    await screen.findByLabelText("Username");

    await user.click(screen.getByRole("button", { name: "Replace Password" }));
    const replaced = document.getElementById("idx-setting-password") as HTMLInputElement;
    expect(replaced.type).toBe("password");
    expect(replaced.getAttribute("autocomplete")).toBe("off");
    await user.type(replaced, "n3w");
    await user.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() =>
      expect(calls.some((c) => c.method === "PUT" && c.path === "/api/v1/indexers/7")).toBe(true),
    );
    const putCall = calls.find((c) => c.method === "PUT" && c.path === "/api/v1/indexers/7");
    expect(
      (putCall?.body as Record<string, Record<string, unknown>>).settings.password,
    ).toBe("n3w");
  });

  it("discards the typed secret when Keep current is clicked", async () => {
    const { calls } = stubEdit();
    const user = userEvent.setup();
    renderForm(fixture, { indexer: savedFixture });
    await screen.findByLabelText("Username");

    await user.click(screen.getByRole("button", { name: "Replace Password" }));
    await user.type(document.getElementById("idx-setting-password") as HTMLInputElement, "x");
    await user.click(screen.getByRole("button", { name: "Keep current" }));
    expect(document.getElementById("idx-setting-password")).toBeNull();

    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(calls.some((c) => c.method === "PUT" && c.path === "/api/v1/indexers/7")).toBe(true),
    );
    const putCall = calls.find((c) => c.method === "PUT" && c.path === "/api/v1/indexers/7");
    expect((putCall?.body as Record<string, Record<string, unknown>>).settings).
      not.toHaveProperty("password");
  });

  it("discards what was typed when Replace is opened again after Keep current", async () => {
    stubEdit();
    const user = userEvent.setup();
    renderForm(fixture, { indexer: savedFixture });
    await screen.findByLabelText("Username");

    await user.click(screen.getByRole("button", { name: "Replace Password" }));
    await user.type(document.getElementById("idx-setting-password") as HTMLInputElement, "x");
    await user.click(screen.getByRole("button", { name: "Keep current" }));
    await user.click(screen.getByRole("button", { name: "Replace Password" }));
    const input = document.getElementById("idx-setting-password") as HTMLInputElement;
    expect(input.value).toBe("");
  });

  it("treats a non-password setting as secret when its saved entry has secret true", async () => {
    const saved = {
      ...savedFixture,
      settings: savedFixture.settings.map((s) =>
        s.name === "sort" ? { name: "sort", secret: true, has_value: true, value: null } : s,
      ),
    };
    const { calls } = stubEdit();
    const user = userEvent.setup();
    renderForm(fixture, { indexer: saved });
    await screen.findByLabelText("Username");

    expect(document.getElementById("idx-setting-sort")).toBeNull();
    expect(document.getElementById("idx-setting-sort-state")?.textContent).toBe("Set");
    expect(screen.getByRole("button", { name: "Replace Sort" })).toBeTruthy();

    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(calls.some((c) => c.method === "PUT" && c.path === "/api/v1/indexers/7")).toBe(true),
    );
    const putCall = calls.find((c) => c.method === "PUT" && c.path === "/api/v1/indexers/7");
    expect((putCall?.body as Record<string, Record<string, unknown>>).settings).
      not.toHaveProperty("sort");
  });

  it("never leaks a stored secret value into the DOM or the PUT body", async () => {
    const saved = {
      ...savedFixture,
      settings: savedFixture.settings.map((s) =>
        s.name === "password"
          ? { name: "password", secret: true, has_value: true, value: "leak-me" }
          : s,
      ),
    };
    const { calls } = stubEdit();
    const user = userEvent.setup();
    const { container } = renderForm(fixture, { indexer: saved });
    await screen.findByLabelText("Username");

    expect(container.textContent).not.toContain("leak-me");
    expect(Array.from(container.querySelectorAll("input")).every((i) => i.value !== "leak-me")).toBe(
      true,
    );

    await user.click(screen.getByRole("button", { name: "Replace Password" }));
    expect((document.getElementById("idx-setting-password") as HTMLInputElement).value).toBe("");

    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(calls.some((c) => c.method === "PUT" && c.path === "/api/v1/indexers/7")).toBe(true),
    );
    const putCall = calls.find((c) => c.method === "PUT" && c.path === "/api/v1/indexers/7");
    expect(JSON.stringify(putCall?.body)).not.toContain("leak-me");
  });

  it("falls back to the definition default for a non-secret setting missing from the saved settings", async () => {
    const definition = {
      ...fixture,
      settings: fixture.settings.map((s) =>
        s.name === "username" ? { ...s, default: "default-user" } : s,
      ),
    };
    stubDefinition(definition);
    renderForm(definition, {
      indexer: {
        ...savedFixture,
        settings: savedFixture.settings.filter((s) => s.name !== "username"),
      },
    });
    await screen.findByLabelText("Username");

    expect((document.getElementById("idx-setting-username") as HTMLInputElement).value).toBe(
      "default-user",
    );
  });

  it("shows Not set for a secret without a stored value", async () => {
    stubEdit();
    renderForm(fixture, {
      indexer: {
        ...savedFixture,
        settings: savedFixture.settings.map((s) =>
          s.name === "password" ? { ...s, has_value: false } : s,
        ),
      },
    });
    await screen.findByLabelText("Username");

    expect(document.getElementById("idx-setting-password-state")?.textContent).toBe("Not set");
  });

  it("tests the saved configuration via /api/v1/indexers/{id}/test", async () => {
    const { calls } = stubEdit();
    const user = userEvent.setup();
    renderForm(fixture, { indexer: savedFixture });
    await screen.findByLabelText("Username");
    expect(screen.getByText("Tests the saved settings.")).toBeTruthy();
    const hint = screen.getByText("Tests the saved settings.");
    expect(hint.closest(".form-actions")).toBeNull();
    expect(screen.getByRole("button", { name: "Test" }).getAttribute("aria-describedby")).toBe(hint.id);
    const actions = screen.getByRole("button", { name: "Save" }).closest(".form-actions") as HTMLElement;
    expect(Array.from(actions.children).map((c) => c.textContent)).toEqual(["Test", "Save", "Cancel"]);

    await user.click(screen.getByRole("button", { name: "Test" }));

    await screen.findByText("Login: ok");
    const testCall = calls.find((c) => c.path === "/api/v1/indexers/7/test");
    expect(testCall?.method).toBe("POST");
    expect(testCall?.body).toEqual({});
    expect(calls.some((c) => c.path === "/api/v1/indexers/test")).toBe(false);
  });

  it("sends query_limit_per_day null when the limit is cleared", async () => {
    const { calls } = stubEdit();
    const user = userEvent.setup();
    renderForm(fixture, { indexer: savedFixture });
    await screen.findByLabelText("Username");

    await user.clear(document.getElementById("idx-query-limit") as HTMLInputElement);
    await user.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() =>
      expect(calls.some((c) => c.method === "PUT" && c.path === "/api/v1/indexers/7")).toBe(true),
    );
    const putCall = calls.find((c) => c.method === "PUT" && c.path === "/api/v1/indexers/7");
    expect((putCall?.body as Record<string, unknown>).query_limit_per_day).toBe(null);
  });

  it("keeps add mode unchanged: Add heading and POST save", async () => {
    const { calls } = stubDefinition(fixture, {
      "POST /api/v1/indexers": () => json(createdIndexer, 201),
    });
    const user = userEvent.setup();
    renderForm();
    await screen.findByLabelText("Username");
    const heading = screen.getByRole("heading", { level: 2 });
    expect(heading.textContent?.startsWith("Add")).toBe(true);

    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(calls.some((c) => c.method === "POST" && c.path === "/api/v1/indexers")).toBe(true),
    );
    expect(calls.some((c) => c.method === "PUT")).toBe(false);
    expect(screen.queryByText("Tests the saved settings.")).toBeNull();
  });

  it("strips script and style contents from info text", async () => {
    stubDefinition();
    const { container } = renderForm();
    await screen.findByLabelText("Username");

    expect(container.textContent).toContain("Line & two");
    expect(container.textContent).not.toContain("alert(1)");
  });

  it("uses btn--primary for Save, not settings-add-btn", async () => {
    stubDefinition();
    renderForm();
    await screen.findByLabelText("Username");

    const save = screen.getByRole("button", { name: "Save" });
    expect(save.className).toContain("btn--primary");
    expect(save.className).not.toContain("settings-add-btn");
  });
});

const CAPTCHA = {
  token: "tok-1",
  image_base64: "iVBORw0KGgo=",
  content_type: "image/png",
};

const SECOND_CAPTCHA = {
  token: "tok-2",
  image_base64: "iVBORw0KGgo=",
  content_type: "image/png",
};

function captchaRequired(captcha: unknown = CAPTCHA) {
  return {
    ok: false,
    login_ok: null,
    modes: null,
    categories: null,
    result_count: null,
    sample: null,
    error_kind: "captcha_required",
    detail: "This indexer needs a captcha",
    captcha,
  };
}

const okTest = {
  ok: true,
  login_ok: true,
  modes: ["search"],
  categories: [1],
  result_count: 5,
  sample: ["A"],
  error_kind: null,
  detail: null,
  captcha: null,
};

describe("IndexerDefinitionForm captcha", () => {
  it("opens the captcha dialog when a draft test requires a captcha", async () => {
    stubDefinition(fixture, {
      "POST /api/v1/indexers/test": () => json(captchaRequired()),
    });
    const user = userEvent.setup();
    renderForm();
    await screen.findByLabelText("Username");

    await user.click(screen.getByRole("button", { name: "Test" }));

    const dialog = await screen.findByRole("dialog", { name: "Solve the captcha" });
    const img = within(dialog).getByRole("img", { name: "Captcha" });
    expect(img.getAttribute("src")).toBe("data:image/png;base64,iVBORw0KGgo=");
  });

  it("re-runs the draft test with the typed code and shows the result", async () => {
    let n = 0;
    const { calls } = stubDefinition(fixture, {
      "POST /api/v1/indexers/test": () => {
        n += 1;
        return n === 1 ? json(captchaRequired()) : json(okTest);
      },
    });
    const user = userEvent.setup();
    renderForm();
    await screen.findByLabelText("Username");

    await user.click(screen.getByRole("button", { name: "Test" }));
    const dialog = await screen.findByRole("dialog", { name: "Solve the captcha" });
    await user.type(within(dialog).getByLabelText("Code"), "ab12");
    await user.click(within(dialog).getByRole("button", { name: "Submit" }));

    await screen.findByText("Login: ok");
    expect(screen.queryByRole("dialog")).toBeNull();

    const posts = calls.filter(
      (c) => c.method === "POST" && c.path === "/api/v1/indexers/test",
    );
    expect(posts).toHaveLength(2);
    expect(posts[1].body).toEqual({
      kind: "cardigann",
      definition_file: "demo",
      url: "https://a.example/",
      settings: { username: "", password: "", freeleech: "false", sort: "time" },
      captcha_token: "tok-1",
      captcha_code: "ab12",
    });
    expect(document.body.innerHTML).not.toContain("ab12");
    expect(
      calls.every(
        (c) => !c.path.includes("ab12") && !c.search.toString().includes("ab12"),
      ),
    ).toBe(true);
  });

  it("swaps in a new captcha and keeps the dialog open after a wrong answer", async () => {
    let n = 0;
    const { calls } = stubDefinition(fixture, {
      "POST /api/v1/indexers/test": () => {
        n += 1;
        if (n === 1) return json(captchaRequired());
        if (n === 2) return json(captchaRequired(SECOND_CAPTCHA));
        return json(okTest);
      },
    });
    const user = userEvent.setup();
    renderForm();
    await screen.findByLabelText("Username");

    await user.click(screen.getByRole("button", { name: "Test" }));
    const firstDialog = await screen.findByRole("dialog", { name: "Solve the captcha" });
    await user.type(within(firstDialog).getByLabelText("Code"), "wrong");
    await user.click(within(firstDialog).getByRole("button", { name: "Submit" }));

    const dialog = await screen.findByRole("dialog", { name: "Solve the captcha" });
    const alert = await within(dialog).findByRole("alert");
    expect(alert.textContent).toBe("That didn't work. Try the new image.");

    await user.type(within(dialog).getByLabelText("Code"), "abcd");
    await user.click(within(dialog).getByRole("button", { name: "Submit" }));
    await screen.findByText("Login: ok");

    const posts = calls.filter(
      (c) => c.method === "POST" && c.path === "/api/v1/indexers/test",
    );
    expect(posts).toHaveLength(3);
    expect((posts[2].body as Record<string, unknown>).captcha_token).toBe("tok-2");
  });

  it("answers a saved indexer's captcha with the exact body", async () => {
    let n = 0;
    const { calls } = stubEdit({
      "POST /api/v1/indexers/7/test": () => {
        n += 1;
        return n === 1 ? json(captchaRequired()) : json(okTest);
      },
    });
    const user = userEvent.setup();
    renderForm(fixture, { indexer: savedFixture });
    await screen.findByLabelText("Username");

    await user.click(screen.getByRole("button", { name: "Test" }));
    const dialog = await screen.findByRole("dialog", { name: "Solve the captcha" });
    await user.type(within(dialog).getByLabelText("Code"), "ab12");
    await user.click(within(dialog).getByRole("button", { name: "Submit" }));

    await screen.findByText("Login: ok");
    expect(screen.queryByRole("dialog")).toBeNull();

    const posts = calls.filter(
      (c) => c.method === "POST" && c.path === "/api/v1/indexers/7/test",
    );
    expect(posts).toHaveLength(2);
    expect(posts[1].body).toEqual({
      captcha_token: "tok-1",
      captcha_code: "ab12",
    });
  });

  it("closes the dialog on cancel without a second test request", async () => {
    const { calls } = stubDefinition(fixture, {
      "POST /api/v1/indexers/test": () => json(captchaRequired()),
    });
    const user = userEvent.setup();
    renderForm();
    await screen.findByLabelText("Username");

    await user.click(screen.getByRole("button", { name: "Test" }));
    const dialog = await screen.findByRole("dialog", { name: "Solve the captcha" });
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));

    expect(screen.queryByRole("dialog")).toBeNull();
    expect(
      calls.filter((c) => c.method === "POST" && c.path === "/api/v1/indexers/test"),
    ).toHaveLength(1);
  });

  it("does not save the indexer when the captcha Submit button is clicked", async () => {
    let n = 0;
    const { calls } = stubDefinition(fixture, {
      "POST /api/v1/indexers/test": () => {
        n += 1;
        return n === 1 ? json(captchaRequired()) : json(okTest);
      },
      "POST /api/v1/indexers": () => json(createdIndexer, 201),
    });
    const user = userEvent.setup();
    renderForm();
    await screen.findByLabelText("Username");
    await user.type(screen.getByLabelText("Name"), "Demo one");

    await user.click(screen.getByRole("button", { name: "Test" }));
    const dialog = await screen.findByRole("dialog", { name: "Solve the captcha" });
    await user.type(within(dialog).getByLabelText("Code"), "ab12");
    await user.click(within(dialog).getByRole("button", { name: "Submit" }));

    await screen.findByText("Login: ok");
    expect(
      calls.filter((c) => c.method === "POST" && c.path === "/api/v1/indexers"),
    ).toHaveLength(0);
  });

  it("does not save the indexer when Enter is pressed in the captcha code field", async () => {
    let n = 0;
    const { calls } = stubDefinition(fixture, {
      "POST /api/v1/indexers/test": () => {
        n += 1;
        return n === 1 ? json(captchaRequired()) : json(okTest);
      },
      "POST /api/v1/indexers": () => json(createdIndexer, 201),
    });
    const user = userEvent.setup();
    renderForm();
    await screen.findByLabelText("Username");
    await user.type(screen.getByLabelText("Name"), "Demo one");

    await user.click(screen.getByRole("button", { name: "Test" }));
    const dialog = await screen.findByRole("dialog", { name: "Solve the captcha" });
    await user.type(within(dialog).getByLabelText("Code"), "ab12{Enter}");

    await screen.findByText("Login: ok");
    expect(
      calls.filter((c) => c.method === "POST" && c.path === "/api/v1/indexers"),
    ).toHaveLength(0);
  });

  it("renders the captcha dialog outside the indexer form", async () => {
    const errors: string[] = [];
    const spy = vi.spyOn(console, "error").mockImplementation((...args: unknown[]) => {
      errors.push(args.map(String).join(" "));
    });
    try {
      stubDefinition(fixture, {
        "POST /api/v1/indexers/test": () => json(captchaRequired()),
      });
      const user = userEvent.setup();
      renderForm();
      await screen.findByLabelText("Username");
      await user.click(screen.getByRole("button", { name: "Test" }));
      const dialog = await screen.findByRole("dialog", { name: "Solve the captcha" });
      expect(dialog.closest("form")).toBeNull();
      expect(
        errors.filter((e) => e.includes("nested") || e.includes("<form>")),
      ).toHaveLength(0);
    } finally {
      spy.mockRestore();
    }
  });

  it("clears the captcha answer result when Test is clicked again", async () => {
    let n = 0;
    const fresh = {
      ...okTest,
      modes: ["search", "tv-search"],
      categories: [1, 2],
      result_count: 99,
      sample: ["Z9"],
    };
    stubDefinition(fixture, {
      "POST /api/v1/indexers/test": () => {
        n += 1;
        return n === 1
          ? json(captchaRequired())
          : n === 2
            ? json(okTest)
            : json(fresh);
      },
    });
    const user = userEvent.setup();
    renderForm();
    await screen.findByLabelText("Username");

    await user.click(screen.getByRole("button", { name: "Test" }));
    const dialog = await screen.findByRole("dialog", { name: "Solve the captcha" });
    await user.type(within(dialog).getByLabelText("Code"), "ab12");
    await user.click(within(dialog).getByRole("button", { name: "Submit" }));
    await screen.findByText("Login: ok");
    expect(screen.getByText("Modes: search")).toBeTruthy();

    await user.click(screen.getByRole("button", { name: "Test" }));
    await screen.findByText("Modes: search, tv-search");
    expect(screen.queryByText("Modes: search")).toBeNull();
    expect(screen.getByText("Categories: 2")).toBeTruthy();
  });

  it("keeps the captcha code out of the console", async () => {
    const methods = ["log", "info", "warn", "error", "debug"] as const;
    const spies = methods.map((m) =>
      vi.spyOn(console, m).mockImplementation(() => {}),
    );
    try {
      let n = 0;
      stubDefinition(fixture, {
        "POST /api/v1/indexers/test": () => {
          n += 1;
          return n === 1 ? json(captchaRequired()) : json(okTest);
        },
      });
      const user = userEvent.setup();
      renderForm();
      await screen.findByLabelText("Username");

      await user.click(screen.getByRole("button", { name: "Test" }));
      const dialog = await screen.findByRole("dialog", { name: "Solve the captcha" });
      await user.type(within(dialog).getByLabelText("Code"), "ab12");
      await user.click(within(dialog).getByRole("button", { name: "Submit" }));
      await screen.findByText("Login: ok");

      for (const spy of spies) {
        for (const args of spy.mock.calls) {
          expect(JSON.stringify(args)).not.toContain("ab12");
        }
      }
    } finally {
      spies.forEach((spy) => spy.mockRestore());
    }
  });

  it("saves a cookie-only definition without a login or a Test", async () => {
    const cookieOnly = {
      ...fixture,
      settings: [
        { name: "cookie", type: "text", label: "Cookie", default: null, options: null },
        {
          name: "info_cookie",
          type: "info_cookie",
          label: "How to get the cookie",
          default: "Log in, then copy the cookie.",
          options: null,
        },
      ],
    };
    const { calls } = stubDefinition(cookieOnly, {
      "POST /api/v1/indexers": () => json(createdIndexer, 201),
    });
    const user = userEvent.setup();
    renderForm(cookieOnly);
    await screen.findByLabelText("Cookie");

    await user.type(screen.getByLabelText("Cookie"), "session=abc123");
    await user.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() =>
      expect(calls.some((c) => c.method === "POST" && c.path === "/api/v1/indexers")).toBe(true),
    );
    const saveCall = calls.find((c) => c.method === "POST" && c.path === "/api/v1/indexers");
    expect(
      (saveCall?.body as Record<string, Record<string, unknown>>).settings.cookie,
    ).toBe("session=abc123");
    expect(calls.some((c) => c.path.endsWith("/test"))).toBe(false);
  });
});
