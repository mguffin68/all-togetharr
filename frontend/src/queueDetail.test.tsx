import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { act, cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactElement } from "react";

import QueuePage, { formatEta, formatSpeed } from "./queue/QueuePage";
import { QueueDetailPanel } from "./queue/QueueDetail";
import { fakeApi, json, noContent, type Handler } from "./test/fakeApi";

const GRABBED_AT = "2026-11-20T12:30:00Z";

function queueItem(id: number, extra: Record<string, unknown> = {}) {
  return {
    id,
    title_id: 8,
    title_name: "Dune",
    title_year: 2021,
    release_name: `Dune.2021.2160p.WEB-DL.DDP5.1.x265-GROUP.${id}`,
    indexer_name: "NZBs",
    quality: "Remux-2160p",
    size_bytes: 1.5 * 1024 ** 3,
    state: "downloading",
    progress: 0.42,
    speed_bps: null,
    eta_seconds: null,
    error_kind: null,
    grabbed_at: GRABBED_AT,
    ...extra,
  };
}

function detailResponse(extra: Record<string, unknown> = {}) {
  return {
    files: [
      { index: 0, path: "Movie (2020)/Movie.mkv", size: 1048576, progress: 0.5, priority: 4 },
      { index: 1, path: "Movie (2020)/Subtitle.srt", size: 51200, progress: 1, priority: 4 },
    ],
    trackers: [
      { url: "http://t.example/announce", tier: 0, status: "working", message: "" },
    ],
    peers: [
      { ip: "1.2.3.4:51413", client: "qBittorrent 5.1.2", progress: 0.42, down_bps: 123456, up_bps: 0 },
    ],
    ...extra,
  };
}

interface ApiOptions {
  downloads?: Handler;
  seeding?: Handler;
  actions1?: Handler;
  detail1?: Handler;
  detail2?: Handler;
  putFile1_0?: Handler;
  putFile1_1?: Handler;
}

function makeApi(opts: ApiOptions = {}) {
  return fakeApi({
    // fakeApi keys by path only, so branch on the state query param to keep
    // the active and seeding fixtures from double-rendering in both sections.
    "GET /api/v1/downloads": (req) =>
      req.search.get("state") === "seeding"
        ? (opts.seeding ?? (() => json({ items: [], client_kind: "embedded" })))(req)
        : (opts.downloads ?? (() => json({ items: [] })))(req),
    "POST /api/v1/downloads/1/actions": opts.actions1 ?? (() => noContent()),
    "GET /api/v1/downloads/1/detail": opts.detail1 ?? (() => json(detailResponse())),
    "GET /api/v1/downloads/2/detail": opts.detail2 ?? (() => json(detailResponse())),
    "PUT /api/v1/downloads/1/files/0": opts.putFile1_0 ?? (() => noContent()),
    "PUT /api/v1/downloads/1/files/1": opts.putFile1_1 ?? (() => noContent()),
  });
}

function renderPage(ui: ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const view = render(
    <MemoryRouter>
      <QueryClientProvider client={client}>{ui}</QueryClientProvider>
    </MemoryRouter>,
  );
  return { ...view, client };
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

describe("queue detail panel", () => {
  // The default tab is General, which shows the merged row's summary. Every
  // test that opens a detail row and immediately expects fetched content must
  // first click the tab whose content it asserts.
  function openTab(name: string) {
    const tabs = screen.getByRole("tablist", { name: "Download details" });
    return within(tabs).getByRole("tab", { name });
  }

  it("details opens the panel and fetches the detail URL", async () => {
    const api = makeApi({
      downloads: () => json({ items: [queueItem(1)] }),
    });

    renderPage(<QueuePage />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    const row = await screen.findByRole("row", { name: "Dune" });

    await userEvent.click(row);

    expect(api.calls.some((c) => c.path === "/api/v1/downloads/1/detail")).toBeTruthy();
    await userEvent.click(openTab("Files"));
    expect(await screen.findByText("Movie (2020)/Movie.mkv")).toBeTruthy();
  });

  it("clicking the row again closes the panel", async () => {
    makeApi({
      downloads: () => json({ items: [queueItem(1)] }),
    });

    renderPage(<QueuePage />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    const row = await screen.findByRole("row", { name: "Dune" });

    await userEvent.click(row);
    await userEvent.click(openTab("Files"));
    expect(await screen.findByText("Movie (2020)/Movie.mkv")).toBeTruthy();

    await userEvent.click(row);
    await waitFor(() => {
      expect(screen.queryByText("Movie (2020)/Movie.mkv")).toBeNull();
    });
  });

  it("opening another row's details closes the first", async () => {
    makeApi({
      downloads: () =>
        json({
          items: [
            queueItem(1, { title_name: "First Movie" }),
            queueItem(2, { title_name: "Second Movie" }),
          ],
        }),
      detail2: () =>
        json({
          ...detailResponse(),
          files: [{ index: 0, path: "Other/file.mp4", size: 2048, progress: 0.3, priority: 4 }],
        }),
    });

    renderPage(<QueuePage />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    const firstRow = await screen.findByRole("row", { name: "First Movie" });
    const secondRow = await screen.findByRole("row", { name: "Second Movie" });

    await userEvent.click(firstRow);
    await userEvent.click(openTab("Files"));
    expect(await screen.findByText("Movie (2020)/Movie.mkv")).toBeTruthy();

    await userEvent.click(secondRow);
    await waitFor(() => {
      expect(screen.queryByText("Movie (2020)/Movie.mkv")).toBeNull();
    });
    await userEvent.click(openTab("Files"));
    expect(await screen.findByText("Other/file.mp4")).toBeTruthy();
  });

  it("files show path and progress", async () => {
    makeApi({
      downloads: () => json({ items: [queueItem(1)] }),
    });

    renderPage(<QueuePage />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    const row = await screen.findByRole("row", { name: "Dune" });
    await userEvent.click(row);
    await userEvent.click(openTab("Files"));

    expect(await screen.findByText("Movie (2020)/Movie.mkv")).toBeTruthy();
    expect(await screen.findByText("50%")).toBeTruthy();
  });

  it("priority select shows the visible option labels", async () => {
    makeApi({
      downloads: () => json({ items: [queueItem(1)] }),
      detail1: () =>
        json({
          ...detailResponse(),
          files: [
            { index: 0, path: "a.mkv", size: 1000, progress: 1, priority: 4 },
            { index: 1, path: "b.mkv", size: 1000, progress: 1, priority: 0 },
            { index: 2, path: "c.mkv", size: 1000, progress: 1, priority: 3 },
          ],
        }),
    });

    renderPage(<QueuePage />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    const row = await screen.findByRole("row", { name: "Dune" });
    await userEvent.click(row);
    await userEvent.click(openTab("Files"));

    expect(await screen.findByText("a.mkv")).toBeTruthy();
    const panel = screen.getByRole("tabpanel");
    const { getAllByRole } = within(panel);
    const selects = getAllByRole("combobox") as HTMLSelectElement[];

    expect(Array.from(selects[0].options).map((o) => o.textContent)).toEqual([
      "Skip",
      "Low",
      "Normal",
      "High",
    ]);
    expect(selects[0].selectedOptions[0].textContent).toBe("Normal");
    expect(selects[1].selectedOptions[0].textContent).toBe("Skip");
    expect(selects[2].selectedOptions[0].textContent).toBe("Custom (3)");
  });

  it("changing a file to Skip PUTs the right URL", async () => {
    const api = makeApi({
      downloads: () => json({ items: [queueItem(1)] }),
    });

    renderPage(<QueuePage />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    const row = await screen.findByRole("row", { name: "Dune" });
    await userEvent.click(row);
    await userEvent.click(openTab("Files"));

    expect(await screen.findByText("Movie (2020)/Movie.mkv")).toBeTruthy();
    const panel = screen.getByRole("tabpanel");
    const { getAllByRole } = within(panel);
    const selects = getAllByRole("combobox");
    await userEvent.selectOptions(selects[0], "0");

    await waitFor(() => {
      const put = api.calls.find(
        (c) => c.path === "/api/v1/downloads/1/files/0" && c.method === "PUT",
      );
      expect(put).toBeTruthy();
      expect(put!.body).toEqual({ priority: 0 });
    });
  });

  it("file controls are disabled while the request is pending", async () => {
    let release: (r: Response) => void = () => {};
    makeApi({
      downloads: () => json({ items: [queueItem(1)] }),
      putFile1_0: () => new Promise<Response>((res) => { release = res; }),
    });

    renderPage(<QueuePage />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    const row = await screen.findByRole("row", { name: "Dune" });
    await userEvent.click(row);
    await userEvent.click(openTab("Files"));

    expect(await screen.findByText("Movie (2020)/Movie.mkv")).toBeTruthy();
    const panel = screen.getByRole("tabpanel");
    const { getAllByRole } = within(panel);
    const selects = getAllByRole("combobox");
    await userEvent.selectOptions(selects[0], "0");

    await waitFor(() => {
      expect((selects[0] as HTMLSelectElement).disabled).toBe(true);
    });
    expect((selects[1] as HTMLSelectElement).disabled).toBe(false);

    release(noContent());
  });

  it("a failed PUT shows its detail only in that file's row", async () => {
    makeApi({
      downloads: () => json({ items: [queueItem(1)] }),
      putFile1_0: () => json({ detail: "Disk is full", error_kind: "storage" }, 502),
    });

    renderPage(<QueuePage />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    const row = await screen.findByRole("row", { name: "Dune" });
    await userEvent.click(row);
    await userEvent.click(openTab("Files"));

    expect(await screen.findByText("Movie (2020)/Movie.mkv")).toBeTruthy();
    const panel = screen.getByRole("tabpanel");
    const { getAllByRole } = within(panel);
    const selects = getAllByRole("combobox") as HTMLSelectElement[];
    await userEvent.selectOptions(selects[0], "1");

    const error = await screen.findByRole("alert");
    expect(error.textContent).toBe("Disk is full");

    const failedRow = screen.getByText("Movie (2020)/Movie.mkv").closest("tr")!;
    const otherRow = screen.getByText("Movie (2020)/Subtitle.srt").closest("tr")!;
    expect(within(failedRow).getByRole("alert").textContent).toBe("Disk is full");
    expect(within(otherRow).queryByRole("alert")).toBeNull();

    // The select snaps back to the server value, and the message clears on the
    // next change of that file.
    expect(selects[0].selectedOptions[0].textContent).toBe("Normal");
  });

  it("the error of one file clears on that file's next change", async () => {
    let failFirst = true;
    makeApi({
      downloads: () => json({ items: [queueItem(1)] }),
      putFile1_0: () => {
        if (failFirst) {
          failFirst = false;
          return json({ detail: "Disk is full", error_kind: "storage" }, 502);
        }
        return noContent();
      },
    });

    renderPage(<QueuePage />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    const row = await screen.findByRole("row", { name: "Dune" });
    await userEvent.click(row);
    await userEvent.click(openTab("Files"));

    expect(await screen.findByText("Movie (2020)/Movie.mkv")).toBeTruthy();
    const panel = screen.getByRole("tabpanel");
    const { getAllByRole } = within(panel);
    const selects = getAllByRole("combobox") as HTMLSelectElement[];
    await userEvent.selectOptions(selects[0], "1");
    expect((await screen.findByRole("alert")).textContent).toBe("Disk is full");

    await userEvent.selectOptions(selects[0], "7");
    await waitFor(() => {
      expect(screen.queryByRole("alert")).toBeNull();
    });
  });

  it("aria-expanded toggles and points at the panel", async () => {
    makeApi({
      downloads: () => json({ items: [queueItem(1)] }),
    });

    renderPage(<QueuePage />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    const row = await screen.findByRole("row", { name: "Dune" });

    expect(row.getAttribute("aria-expanded")).toBe("false");

    await userEvent.click(row);
    await waitFor(() => {
      expect(row.getAttribute("aria-expanded")).toBe("true");
    });
    expect(row.getAttribute("aria-controls")).toBe("queue-detail-1");
    expect(document.getElementById("queue-detail-1")).toBeTruthy();

    await userEvent.click(row);
    await waitFor(() => {
      expect(row.getAttribute("aria-expanded")).toBe("false");
    });
    expect(document.getElementById("queue-detail-1")).toBeNull();
  });

  it("row click stays enabled while a row action is pending", async () => {
    let release: (r: Response) => void = () => {};
    makeApi({
      downloads: () => json({ items: [queueItem(1)] }),
      actions1: () => new Promise<Response>((res) => { release = res; }),
    });

    renderPage(<QueuePage />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    const row = await screen.findByRole("row", { name: "Dune" });
    await userEvent.click(within(row).getByRole("button", { name: "Pause Dune" }));

    await waitFor(() => {
      expect((within(row).getByRole("button", { name: "Pause Dune" }) as HTMLButtonElement).disabled).toBe(true);
    });

    // The row itself is not disabled while its action runs: it is marked
    // aria-busy (per the brief) and still opens the detail on click.
    expect(row.getAttribute("aria-busy")).toBe("true");
    await userEvent.click(row);
    await userEvent.click(openTab("Files"));
    expect(await screen.findByText("Movie (2020)/Movie.mkv")).toBeTruthy();

    release(noContent());
  });

  it("trackers show the status words", async () => {
    makeApi({
      downloads: () => json({ items: [queueItem(1)] }),
      detail1: () =>
        json({
          ...detailResponse(),
          trackers: [
            { url: "http://t.example/announce", tier: 0, status: "working", message: "" },
            { url: "http://t2.example/announce", tier: 1, status: "error", message: "Timeout" },
            { url: "http://t3.example/announce", tier: 0, status: "updating", message: "" },
          ],
        }),
    });

    renderPage(<QueuePage />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    const row = await screen.findByRole("row", { name: "Dune" });
    await userEvent.click(row);
    await userEvent.click(openTab("Trackers"));

    expect(await screen.findByText("Working")).toBeTruthy();
    expect(await screen.findByText("Error")).toBeTruthy();
    expect(await screen.findByText("Updating")).toBeTruthy();
  });

  it("an empty peers list shows No peers connected", async () => {
    makeApi({
      downloads: () => json({ items: [queueItem(1)] }),
      detail1: () =>
        json({
          ...detailResponse(),
          peers: [],
        }),
    });

    renderPage(<QueuePage />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    const row = await screen.findByRole("row", { name: "Dune" });
    await userEvent.click(row);
    await userEvent.click(openTab("Peers"));

    expect(await screen.findByText("No peers connected.")).toBeTruthy();
  });

  it("empty files show the metadata message", async () => {
    makeApi({
      downloads: () => json({ items: [queueItem(1)] }),
      detail1: () =>
        json({
          files: [],
          trackers: [],
          peers: [],
        }),
    });

    renderPage(<QueuePage />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    const row = await screen.findByRole("row", { name: "Dune" });
    await userEvent.click(row);
    await userEvent.click(openTab("Files"));

    expect(
      await screen.findByText("No files yet. Waiting for the torrent's metadata."),
    ).toBeTruthy();
  });

  it("empty files still show trackers and peers", async () => {
    makeApi({
      downloads: () => json({ items: [queueItem(1)] }),
      detail1: () => json({ ...detailResponse(), files: [] }),
    });

    renderPage(<QueuePage />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    const row = await screen.findByRole("row", { name: "Dune" });
    await userEvent.click(row);

    await userEvent.click(openTab("Files"));
    expect(
      await screen.findByText("No files yet. Waiting for the torrent's metadata."),
    ).toBeTruthy();

    await userEvent.click(openTab("Trackers"));
    expect(await screen.findByText("http://t.example/announce")).toBeTruthy();
    expect(await screen.findByText("Working")).toBeTruthy();

    await userEvent.click(openTab("Peers"));
    expect(await screen.findByText("1.2.3.4:51413")).toBeTruthy();
  });

  it("peer progress is clamped to 0-100%", async () => {
    makeApi({
      downloads: () => json({ items: [queueItem(1)] }),
      detail1: () =>
        json({
          ...detailResponse(),
          peers: [
            { ip: "1.2.3.4:1", client: "qBittorrent", progress: 1.5, down_bps: 0, up_bps: 0 },
            { ip: "5.6.7.8:2", client: "Transmission", progress: -0.2, down_bps: 0, up_bps: 0 },
          ],
        }),
    });

    renderPage(<QueuePage />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    const row = await screen.findByRole("row", { name: "Dune" });
    await userEvent.click(row);
    await userEvent.click(openTab("Peers"));

    const overRow = (await screen.findByText("1.2.3.4:1")).closest("tr")!;
    const underRow = screen.getByText("5.6.7.8:2").closest("tr")!;
    expect(within(overRow).getByText("100%")).toBeTruthy();
    expect(within(underRow).getByText("0%")).toBeTruthy();
  });

  it("only the Peers table carries the peer column width classes", async () => {
    makeApi({ downloads: () => json({ items: [queueItem(1)] }) });

    renderPage(<QueuePage />);

    await userEvent.click(await screen.findByRole("row", { name: "Dune" }));
    await userEvent.click(openTab("Peers"));
    await screen.findByText("1.2.3.4:51413");
    const heads = within(screen.getByRole("tabpanel")).getAllByRole("columnheader");
    expect(heads.map((head) => [head.textContent, head.className])).toEqual([
      ["Address", "queue-peers-col-address"],
      ["Client", "queue-peers-col-client hide-mobile"],
      ["Progress", "queue-peers-col-progress"],
      ["Down", "queue-peers-col-down"],
      ["Up", "queue-peers-col-up hide-mobile"],
    ]);

    for (const tab of ["Trackers", "Files"]) {
      await userEvent.click(openTab(tab));
      const panel = screen.getByRole("tabpanel");
      expect(within(panel).getAllByRole("columnheader").length).toBeGreaterThan(0);
      expect(panel.querySelector('[class*="queue-peers-col-"]')).toBeNull();
    }
  });

  it("a peer with a country shows its flag before the address and keeps the address title", async () => {
    makeApi({
      downloads: () => json({ items: [queueItem(1)] }),
      detail1: () =>
        json({
          ...detailResponse(),
          peers: [
            {
              ip: "10.0.0.1:1",
              country: "DE",
              client: "qBittorrent",
              progress: 0.5,
              down_bps: 0,
              up_bps: 0,
            },
          ],
        }),
    });

    renderPage(<QueuePage />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    const row = await screen.findByRole("row", { name: "Dune" });
    await userEvent.click(row);
    await userEvent.click(openTab("Peers"));

    const peerRow = (await screen.findByText("10.0.0.1:1")).closest("tr")!;
    const flag = within(peerRow).getByRole("img", { name: "Germany" });
    expect(flag.tagName).toBe("IMG");
    expect(flag.getAttribute("title")).toBe("Germany");
    const src = flag.getAttribute("src") ?? "";
    expect(src).toContain("de.svg");
    expect(src.startsWith("data:")).toBe(false);
    expect(src.startsWith("http")).toBe(false);

    const addressCell = within(peerRow).getByTitle("10.0.0.1:1");
    expect(addressCell.tagName).toBe("TD");
    expect(within(addressCell).getByRole("img", { name: "Germany" })).toBe(flag);
    expect(addressCell.firstChild).toBe(flag);
  });

  it.each([
    ["null", null],
    ["missing", undefined],
  ])("a peer with country %s shows the unknown placeholder", async (_label, country) => {
    const peer: Record<string, unknown> = {
      ip: "10.0.0.2:2",
      client: "qBittorrent",
      progress: 0.5,
      down_bps: 0,
      up_bps: 0,
    };
    if (country !== undefined) peer.country = country;
    makeApi({
      downloads: () => json({ items: [queueItem(1)] }),
      detail1: () => json({ ...detailResponse(), peers: [peer] }),
    });

    renderPage(<QueuePage />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    const row = await screen.findByRole("row", { name: "Dune" });
    await userEvent.click(row);
    await userEvent.click(openTab("Peers"));

    const peerRow = (await screen.findByText("10.0.0.2:2")).closest("tr")!;
    const placeholder = within(peerRow).getByRole("img", { name: "Unknown country" });
    expect(placeholder.tagName).toBe("SPAN");
    expect(placeholder.getAttribute("title")).toBe("Unknown country");
    expect(within(peerRow).queryByRole("img", { name: "Germany" })).toBeNull();
    expect(peerRow.querySelector("img")).toBeNull();
    const addressCell = within(peerRow).getByTitle("10.0.0.2:2");
    expect(addressCell.tagName).toBe("TD");
    expect(addressCell.firstChild).toBe(placeholder);
  });

  it("closes the panel when its download leaves the queue", async () => {
    let listCalls = 0;
    makeApi({
      downloads: () => {
        listCalls += 1;
        return json({ items: listCalls === 1 ? [queueItem(1)] : [] });
      },
    });

    const { client } = renderPage(<QueuePage />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    const row = await screen.findByRole("row", { name: "Dune" });
    await userEvent.click(row);
    await userEvent.click(openTab("Files"));
    expect(await screen.findByText("Movie (2020)/Movie.mkv")).toBeTruthy();

    await act(async () => {
      await client.refetchQueries({ queryKey: ["queue"] });
    });

    await waitFor(() => {
      expect(screen.queryByText("Movie (2020)/Movie.mkv")).toBeNull();
    });
  });

  it("a 409 shows its detail and a Retry button", async () => {
    const api = makeApi({
      downloads: () => json({ items: [queueItem(1)] }),
      detail1: () => json({ detail: "This download is no longer in the download client" }, 409),
    });

    renderPage(<QueuePage />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    const row = await screen.findByRole("row", { name: "Dune" });
    await userEvent.click(row);

    // The default General tab shows the error line + Retry.
    const panel = screen.getByRole("tabpanel");
    expect(
      within(panel).getByText("This download is no longer in the download client"),
    ).toBeTruthy();
    const retry = within(panel).getByRole("button", { name: "Retry" });
    expect(retry).toBeTruthy();

    const callsBefore = api.calls.filter((c) => c.path === "/api/v1/downloads/1/detail").length;
    await userEvent.click(retry);

    await waitFor(() => {
      const callsAfter = api.calls.filter((c) => c.path === "/api/v1/downloads/1/detail").length;
      expect(callsAfter).toBeGreaterThan(callsBefore);
    });
  });

  it("Close button closes the panel", async () => {
    makeApi({
      downloads: () => json({ items: [queueItem(1)] }),
    });

    renderPage(<QueuePage />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    const row = await screen.findByRole("row", { name: "Dune" });
    await userEvent.click(row);
    await userEvent.click(openTab("Files"));

    expect(await screen.findByText("Movie (2020)/Movie.mkv")).toBeTruthy();

    const closeBtn = screen.getByRole("button", { name: "Close details" });
    await userEvent.click(closeBtn);

    await waitFor(() => {
      expect(screen.queryByText("Movie (2020)/Movie.mkv")).toBeNull();
    });
  });

  it("readOnly hides the priority column and its selects", async () => {
    makeApi();

    renderPage(
      <QueueDetailPanel
        id={1}
        label="Dune"
        onClose={() => {}}
        readOnly
        summary={[
          { label: "Release", value: "Dune.2021.2160p.WEB-DL.DDP5.1.x265-GROUP" },
          { label: "Quality", value: "Remux-2160p" },
        ]}
      />,
    );

    await userEvent.click(openTab("Files"));
    expect(await screen.findByText("Movie (2020)/Movie.mkv")).toBeTruthy();

    const panel = screen.getByRole("tabpanel");
    expect(within(panel).queryByText("Priority")).toBeNull();
    expect(within(panel).queryByRole("combobox")).toBeNull();
  });

  it("without the readOnly prop the priority selects are shown", async () => {
    makeApi();

    renderPage(
      <QueueDetailPanel
        id={1}
        label="Dune"
        onClose={() => {}}
        summary={[
          { label: "Release", value: "Dune.2021.2160p.WEB-DL.DDP5.1.x265-GROUP" },
          { label: "Quality", value: "Remux-2160p" },
        ]}
      />,
    );

    await userEvent.click(openTab("Files"));
    expect(await screen.findByText("Movie (2020)/Movie.mkv")).toBeTruthy();

    const panel = screen.getByRole("tabpanel");
    expect(within(panel).getByText("Priority")).toBeTruthy();
    expect(within(panel).getAllByRole("combobox").length).toBe(2);
  });

  // ── New tests required by the plan ──

  it("defaults to the General tab with only its panel in the DOM", async () => {
    makeApi();

    renderPage(
      <QueueDetailPanel
        id={1}
        label="Dune"
        onClose={() => {}}
        summary={[
          { label: "Release", value: "Dune.2021.2160p.WEB-DL.DDP5.1.x265-GROUP" },
          { label: "Quality", value: "Remux-2160p" },
          { label: "Rule", value: "Ratio: 1.25 / 2.00\nThen: Remove download" },
        ]}
      />,
    );

    const tabs = screen.getByRole("tablist", { name: "Download details" });
    const generalTab = within(tabs).getByRole("tab", { name: "General" });
    const trackersTab = within(tabs).getByRole("tab", { name: "Trackers" });
    const peersTab = within(tabs).getByRole("tab", { name: "Peers" });
    const filesTab = within(tabs).getByRole("tab", { name: "Files" });

    expect(generalTab.getAttribute("aria-selected")).toBe("true");
    expect(trackersTab.getAttribute("aria-selected")).toBe("false");
    expect(peersTab.getAttribute("aria-selected")).toBe("false");
    expect(filesTab.getAttribute("aria-selected")).toBe("false");

    // Each tab points at its own panel.
    expect(generalTab.getAttribute("aria-controls")).toBe("queue-detail-1-panel-general");
    expect(trackersTab.getAttribute("aria-controls")).toBe("queue-detail-1-panel-trackers");
    expect(peersTab.getAttribute("aria-controls")).toBe("queue-detail-1-panel-peers");
    expect(filesTab.getAttribute("aria-controls")).toBe("queue-detail-1-panel-files");

    // Exactly one tabpanel is in the DOM: the selected one.
    expect(screen.getAllByRole("tabpanel")).toHaveLength(1);
    const panel = screen.getByRole("tabpanel");
    expect(panel.getAttribute("id")).toBe("queue-detail-1-panel-general");
    expect(panel.getAttribute("aria-labelledby")).toBe("queue-detail-1-tab-general");

    // The summary is rendered immediately, including the multi-line Rule.
    expect(within(panel).getByText("Release")).toBeTruthy();
    const releaseValue = within(panel).getByText("Dune.2021.2160p.WEB-DL.DDP5.1.x265-GROUP");
    // The Release value carries its full name in a tooltip.
    expect(releaseValue.getAttribute("title")).toBe("Dune.2021.2160p.WEB-DL.DDP5.1.x265-GROUP");
    expect(within(panel).getByText("Ratio: 1.25 / 2.00")).toBeTruthy();
    expect(within(panel).getByText("Then: Remove download")).toBeTruthy();

    // Inactive tabs' content is absent from the DOM.
    expect(screen.queryByText("Movie (2020)/Movie.mkv")).toBeNull();
    expect(screen.queryByText("http://t.example/announce")).toBeNull();
    expect(screen.queryByText("No peers connected.")).toBeNull();
    expect(screen.queryByText("Loading details…")).toBeNull();
    expect(screen.queryByRole("combobox")).toBeNull();
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
  });

  it("shows the summary entries while the detail request is pending", async () => {
    makeApi({
      detail1: () => new Promise<Response>(() => {}),
    });

    renderPage(
      <QueueDetailPanel
        id={1}
        label="Dune"
        onClose={() => {}}
        summary={[
          { label: "Release", value: "Dune.2021.2160p.WEB-DL.DDP5.1.x265-GROUP" },
          { label: "Quality", value: "Remux-2160p" },
        ]}
      />,
    );

    // General shows the summary immediately, not "Loading details…".
    const generalPanel = screen.getByRole("tabpanel");
    expect(within(generalPanel).getByText("Release")).toBeTruthy();
    expect(within(generalPanel).getByText("Dune.2021.2160p.WEB-DL.DDP5.1.x265-GROUP")).toBeTruthy();
    expect(within(generalPanel).queryByText("Loading details…")).toBeNull();

    // But the other tabs show "Loading details…" while pending, and no files.
    const tabs = screen.getByRole("tablist", { name: "Download details" });

    await userEvent.click(within(tabs).getByRole("tab", { name: "Trackers" }));
    expect(screen.getByRole("tabpanel").textContent).toContain("Loading details…");
    expect(screen.queryByText("http://t.example/announce")).toBeNull();

    await userEvent.click(within(tabs).getByRole("tab", { name: "Peers" }));
    expect(screen.getByRole("tabpanel").textContent).toContain("Loading details…");
    expect(screen.queryByText("No peers connected.")).toBeNull();

    await userEvent.click(within(tabs).getByRole("tab", { name: "Files" }));
    expect(screen.getByRole("tabpanel").textContent).toContain("Loading details…");
    expect(screen.queryByText("Movie (2020)/Movie.mkv")).toBeNull();
    expect(screen.queryByRole("combobox")).toBeNull();
  });

  it("keeps the summary on detail error and still offers a single Retry", async () => {
    const api = makeApi({
      detail1: () => json({ detail: "Storage backend is offline" }, 502),
    });

    renderPage(
      <QueueDetailPanel
        id={1}
        label="Dune"
        onClose={() => {}}
        summary={[
          { label: "Release", value: "Dune.2021.2160p.WEB-DL.DDP5.1.x265-GROUP" },
          { label: "Quality", value: "Remux-2160p" },
        ]}
      />,
    );

    // The summary is shown immediately; the error block appears once the
    // request fails.
    expect(await screen.findByText("Storage backend is offline")).toBeTruthy();
    const panel = screen.getByRole("tabpanel");
    expect(within(panel).getByText("Release")).toBeTruthy();
    expect(within(panel).getByText("Dune.2021.2160p.WEB-DL.DDP5.1.x265-GROUP")).toBeTruthy();

    const retry = within(panel).getByRole("button", { name: "Retry" });
    const callsBefore = api.calls.filter((c) => c.path === "/api/v1/downloads/1/detail").length;
    await userEvent.click(retry);
    await waitFor(() => {
      const callsAfter = api.calls.filter((c) => c.path === "/api/v1/downloads/1/detail").length;
      expect(callsAfter).toBeGreaterThan(callsBefore);
    });

    // Switching to another tab still shows the error line (and a single Retry).
    const tabs = screen.getByRole("tablist", { name: "Download details" });
    await userEvent.click(within(tabs).getByRole("tab", { name: "Trackers" }));
    const trackersPanel = screen.getByRole("tabpanel");
    expect(within(trackersPanel).getByText("Storage backend is offline")).toBeTruthy();
    expect(within(trackersPanel).getByRole("button", { name: "Retry" })).toBeTruthy();
    expect(screen.getAllByRole("button", { name: "Retry" })).toHaveLength(1);
  });

  it("moves the tab selection and focus with the arrow keys, wrapping at the ends", async () => {
    makeApi({
      downloads: () => json({ items: [queueItem(1)] }),
    });

    renderPage(<QueuePage />);

    await screen.findByRole("heading", { level: 2, name: "Queue" });
    const row = await screen.findByRole("row", { name: "Dune" });
    await userEvent.click(row);

    const tabs = screen.getByRole("tablist", { name: "Download details" });
    const generalTab = within(tabs).getByRole("tab", { name: "General" });
    const trackersTab = within(tabs).getByRole("tab", { name: "Trackers" });
    const peersTab = within(tabs).getByRole("tab", { name: "Peers" });
    const filesTab = within(tabs).getByRole("tab", { name: "Files" });

    // Roving tabindex: only the selected tab is in the tab order.
    expect(generalTab.getAttribute("tabindex")).toBe("0");
    expect(trackersTab.getAttribute("tabindex")).toBe("-1");
    expect(peersTab.getAttribute("tabindex")).toBe("-1");
    expect(filesTab.getAttribute("tabindex")).toBe("-1");

    // ArrowRight from General selects Trackers and moves focus there.
    generalTab.focus();
    await userEvent.keyboard("{ArrowRight}");
    expect(trackersTab.getAttribute("aria-selected")).toBe("true");
    expect(generalTab.getAttribute("aria-selected")).toBe("false");
    expect(document.activeElement).toBe(trackersTab);
    expect(screen.getByRole("tabpanel").getAttribute("id")).toBe("queue-detail-1-panel-trackers");

    // ArrowLeft from Trackers goes back to General.
    await userEvent.keyboard("{ArrowLeft}");
    expect(generalTab.getAttribute("aria-selected")).toBe("true");
    expect(document.activeElement).toBe(generalTab);

    // ArrowLeft from General wraps to Files; ArrowRight from Files wraps to General.
    await userEvent.keyboard("{ArrowLeft}");
    expect(filesTab.getAttribute("aria-selected")).toBe("true");
    expect(document.activeElement).toBe(filesTab);

    await userEvent.keyboard("{ArrowRight}");
    expect(generalTab.getAttribute("aria-selected")).toBe("true");
    expect(document.activeElement).toBe(generalTab);

    // Home and End jump to the first and last tab.
    filesTab.focus();
    await userEvent.keyboard("{Home}");
    expect(generalTab.getAttribute("aria-selected")).toBe("true");
    expect(document.activeElement).toBe(generalTab);

    await userEvent.keyboard("{End}");
    expect(filesTab.getAttribute("aria-selected")).toBe("true");
    expect(document.activeElement).toBe(filesTab);

    // Arrow keys on a tab do not toggle the row.
    expect(row.getAttribute("aria-expanded")).toBe("true");
    expect(screen.getByRole("tabpanel")).toBeTruthy();

    // Enter and Space on a focused tab activate it natively.
    peersTab.focus();
    await userEvent.keyboard("{Enter}");
    expect(peersTab.getAttribute("aria-selected")).toBe("true");
    expect(screen.getByRole("tabpanel").getAttribute("id")).toBe("queue-detail-1-panel-peers");

    generalTab.focus();
    await userEvent.keyboard(" ");
    expect(generalTab.getAttribute("aria-selected")).toBe("true");
    expect(screen.getByRole("tabpanel").getAttribute("id")).toBe("queue-detail-1-panel-general");
  });

  it("shows only the selected tab's content on success", async () => {
    makeApi({
      detail1: () =>
        json({
          files: [],
          trackers: [],
          peers: [],
        }),
    });

    renderPage(
      <QueueDetailPanel
        id={1}
        label="Dune"
        onClose={() => {}}
        summary={[
          { label: "Release", value: "Dune.2021.2160p.WEB-DL.DDP5.1.x265-GROUP" },
          { label: "Quality", value: "Remux-2160p" },
        ]}
      />,
    );

    const tabs = screen.getByRole("tablist", { name: "Download details" });

    await userEvent.click(within(tabs).getByRole("tab", { name: "Trackers" }));
    let panel = screen.getByRole("tabpanel");
    expect(within(panel).getByRole("columnheader", { name: "URL" })).toBeTruthy();
    expect(within(panel).queryByText("No files yet. Waiting for the torrent's metadata.")).toBeNull();
    expect(within(panel).queryByText("No peers connected.")).toBeNull();

    await userEvent.click(within(tabs).getByRole("tab", { name: "Peers" }));
    panel = screen.getByRole("tabpanel");
    expect(within(panel).getByText("No peers connected.")).toBeTruthy();
    expect(within(panel).queryByRole("columnheader", { name: "URL" })).toBeNull();

    await userEvent.click(within(tabs).getByRole("tab", { name: "Files" }));
    panel = screen.getByRole("tabpanel");
    expect(within(panel).getByText("No files yet. Waiting for the torrent's metadata.")).toBeTruthy();
    expect(within(panel).queryByText("No peers connected.")).toBeNull();

    await userEvent.click(within(tabs).getByRole("tab", { name: "General" }));
    panel = screen.getByRole("tabpanel");
    expect(within(panel).getByText("Release")).toBeTruthy();
    expect(within(panel).queryByText("No files yet. Waiting for the torrent's metadata.")).toBeNull();
  });
});
