import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import DeleteFileDialog from "./components/DeleteFileDialog";
import { formatSize } from "./format";

const FILE_PATH = "/data/media/Severance/Severance.S01E01.mkv";
const FILE_SIZE = 1.5 * 1024 ** 3;

function stubFetch(impl: () => Promise<Response>) {
  const fetchMock = vi.fn(impl);
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function okResponse() {
  return new Response("{}", { status: 200 });
}

function renderDialog() {
  const onClose = vi.fn();
  const onInvalidated = vi.fn();
  const utils = render(
    <DeleteFileDialog
      titleId="7"
      fileId={9}
      filePath={FILE_PATH}
      fileSize={FILE_SIZE}
      onClose={onClose}
      onInvalidated={onInvalidated}
    />,
  );
  return { ...utils, onClose, onInvalidated };
}

function getDialog() {
  return screen.getByRole("dialog", { name: "Delete file" });
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("DeleteFileDialog — contents", () => {
  it("renders the path, the formatted size and the hardlink caveat", () => {
    stubFetch(async () => okResponse());
    renderDialog();

    const dialog = getDialog();
    expect(
      within(dialog).getByText(FILE_PATH),
    ).toBeTruthy();
    expect(
      within(dialog).getByText(`${formatSize(FILE_SIZE)} will be removed from disk.`),
    ).toBeTruthy();
    expect(
      within(dialog).getByText(
        "If this file is a hardlink into a download folder, the space is only freed when the download is removed too.",
      ),
    ).toBeTruthy();
  });
});

describe("DeleteFileDialog — delete", () => {
  it("calls DELETE once on /api/v1/titles/7/files/9, then invalidates and closes", async () => {
    const fetchMock = stubFetch(async () => okResponse());
    const { onClose, onInvalidated } = renderDialog();

    await userEvent.click(within(getDialog()).getByRole("button", { name: "Delete" }));

    await waitFor(() => {
      expect(onClose).toHaveBeenCalledTimes(1);
    });
    expect(onInvalidated).toHaveBeenCalledTimes(1);
    // onInvalidated runs before onClose.
    expect(onInvalidated.mock.invocationCallOrder[0]).toBeLessThan(
      onClose.mock.invocationCallOrder[0],
    );

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, options] = fetchMock.mock.calls[0] as unknown as [
      string,
      RequestInit,
    ];
    expect(url).toBe("/api/v1/titles/7/files/9");
    expect(options.method).toBe("DELETE");
  });

  it("shows Deleting… and disables the button while the request is pending", async () => {
    let resolveFetch: ((res: Response) => void) | null = null;
    stubFetch(
      () =>
        new Promise<Response>((resolve) => {
          resolveFetch = resolve;
        }),
    );
    const { onClose } = renderDialog();

    const deleteBtn = within(getDialog()).getByRole<HTMLButtonElement>("button", { name: "Delete" });
    await userEvent.click(deleteBtn);

    expect(deleteBtn.disabled).toBe(true);
    expect(deleteBtn.textContent).toBe("Deleting…");

    resolveFetch!(okResponse());

    await waitFor(() => {
      expect(onClose).toHaveBeenCalledTimes(1);
    });
  });
});

describe("DeleteFileDialog — cancel paths never fetch", () => {
  it("Cancel calls onClose and never fetches", async () => {
    const fetchMock = stubFetch(async () => okResponse());
    const { onClose } = renderDialog();

    await userEvent.click(within(getDialog()).getByRole("button", { name: "Cancel" }));

    expect(onClose).toHaveBeenCalledTimes(1);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("Escape calls onClose and never fetches", async () => {
    const fetchMock = stubFetch(async () => okResponse());
    const { onClose } = renderDialog();

    await userEvent.keyboard("{Escape}");

    expect(onClose).toHaveBeenCalledTimes(1);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("an overlay click calls onClose and never fetches", async () => {
    const fetchMock = stubFetch(async () => okResponse());
    const { onClose } = renderDialog();

    const overlay = document.querySelector(".remove-dialog-overlay");
    expect(overlay).toBeTruthy();
    await userEvent.click(overlay!);

    expect(onClose).toHaveBeenCalledTimes(1);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("a click inside the dialog does not close it", async () => {
    stubFetch(async () => okResponse());
    const { onClose } = renderDialog();

    await userEvent.click(within(getDialog()).getByRole("heading", { name: "Delete file" }));

    expect(onClose).not.toHaveBeenCalled();
  });
});

describe("DeleteFileDialog — focus management", () => {
  it("moves focus into the dialog when it opens", () => {
    stubFetch(async () => okResponse());
    renderDialog();

    const dialog = getDialog();
    expect(document.activeElement).toBeTruthy();
    expect(dialog.contains(document.activeElement)).toBe(true);
    // Focus lands on the first focusable element, the Cancel button.
    expect(document.activeElement).toBe(
      within(dialog).getByRole("button", { name: "Cancel" }),
    );
  });

  it("Tab from the last control wraps to the first", async () => {
    stubFetch(async () => okResponse());
    renderDialog();

    const dialog = getDialog();
    const deleteBtn = within(dialog).getByRole("button", { name: "Delete" });
    deleteBtn.focus();
    expect(document.activeElement).toBe(deleteBtn);

    await userEvent.tab();

    expect(dialog.contains(document.activeElement)).toBe(true);
    expect(document.activeElement).toBe(
      within(dialog).getByRole("button", { name: "Cancel" }),
    );
  });

  it("Shift+Tab from the first control wraps to the last", async () => {
    stubFetch(async () => okResponse());
    renderDialog();

    const dialog = getDialog();
    const cancelBtn = within(dialog).getByRole("button", { name: "Cancel" });
    cancelBtn.focus();
    expect(document.activeElement).toBe(cancelBtn);

    await userEvent.tab({ shift: true });

    expect(dialog.contains(document.activeElement)).toBe(true);
    expect(document.activeElement).toBe(
      within(dialog).getByRole("button", { name: "Delete" }),
    );
  });

  it("restores focus to the opener after the dialog unmounts", async () => {
    function Openable() {
      const [open, setOpen] = useState(false);
      return (
        <>
          <button onClick={() => setOpen(true)}>Open dialog</button>
          {open && (
            <DeleteFileDialog
              titleId="7"
              fileId={9}
              filePath={FILE_PATH}
              fileSize={FILE_SIZE}
              onClose={() => setOpen(false)}
              onInvalidated={() => {}}
            />
          )}
        </>
      );
    }
    stubFetch(async () => okResponse());
    render(<Openable />);

    const opener = screen.getByRole("button", { name: "Open dialog" });
    await userEvent.click(opener);
    expect(getDialog()).toBeTruthy();

    await userEvent.keyboard("{Escape}");

    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    expect(document.activeElement).toBe(opener);
  });
});

describe("DeleteFileDialog — pending guard", () => {
  it("a second submit while the DELETE is pending does not fire another fetch", async () => {
    let resolveFetch: ((res: Response) => void) | null = null;
    const fetchMock = stubFetch(
      () =>
        new Promise<Response>((resolve) => {
          resolveFetch = resolve;
        }),
    );
    renderDialog();

    await userEvent.click(within(getDialog()).getByRole("button", { name: "Delete" }));
    expect(fetchMock).toHaveBeenCalledTimes(1);

    // Submit the form again while the first DELETE is still pending.
    const form = getDialog().querySelector("form");
    expect(form).toBeTruthy();
    fireEvent.submit(form!);
    expect(fetchMock).toHaveBeenCalledTimes(1);

    resolveFetch!(okResponse());
    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledTimes(1);
    });
  });
});

describe("DeleteFileDialog — errors", () => {
  it("a 409 shows the detail in role=alert and does not close", async () => {
    stubFetch(async () =>
      new Response(
        JSON.stringify({ detail: "File outside every configured root folder: /x" }),
        { status: 409 },
      ),
    );
    const { onClose, onInvalidated } = renderDialog();

    await userEvent.click(within(getDialog()).getByRole("button", { name: "Delete" }));

    await waitFor(() => {
      expect(screen.getByRole("alert").textContent).toBe(
        "File outside every configured root folder: /x",
      );
    });
    // The dialog stays open and the Delete button is usable again.
    expect(getDialog()).toBeTruthy();
    expect(onClose).not.toHaveBeenCalled();
    expect(onInvalidated).not.toHaveBeenCalled();
    const retryBtn = within(getDialog()).getByRole<HTMLButtonElement>("button", { name: "Delete" });
    expect(retryBtn.disabled).toBe(false);
  });

  it("a network failure shows the can't-reach message and does not invalidate", async () => {
    stubFetch(async () => {
      throw new TypeError("Failed to fetch");
    });
    const { onClose, onInvalidated } = renderDialog();

    await userEvent.click(within(getDialog()).getByRole("button", { name: "Delete" }));

    await waitFor(() => {
      expect(screen.getByRole("alert").textContent).toBe(
        "Can't reach the server. Check that the backend is running.",
      );
    });
    expect(onClose).not.toHaveBeenCalled();
    expect(onInvalidated).not.toHaveBeenCalled();
  });
});