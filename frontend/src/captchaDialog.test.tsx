import { afterEach, describe, expect, it, vi } from "vitest";
import { render, screen, cleanup, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import CaptchaDialog, { type CaptchaChallenge } from "./indexers/CaptchaDialog";

const CAPTCHA: CaptchaChallenge = {
  token: "tok-1",
  image_base64: "iVBORw0KGgo=",
  content_type: "image/png",
};

function deferred() {
  let resolve!: () => void;
  let reject!: (err: Error) => void;
  const promise = new Promise<void>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

afterEach(cleanup);
afterEach(() => {
  vi.restoreAllMocks();
});

describe("CaptchaDialog", () => {
  it("renders the captcha image with a data URL", () => {
    render(
      <CaptchaDialog captcha={CAPTCHA} onSubmit={vi.fn()} onCancel={vi.fn()} />
    );
    const img = screen.getByRole("img", { name: "Captcha" });
    expect(img.getAttribute("src")).toBe("data:image/png;base64,iVBORw0KGgo=");
  });

  it("does not render the image for non-displayable content types", async () => {
    const user = userEvent.setup();
    for (const contentType of ["text/html", "image/svg+xml"]) {
      cleanup();
      render(
        <CaptchaDialog
          captcha={{ ...CAPTCHA, content_type: contentType }}
          onSubmit={vi.fn()}
          onCancel={vi.fn()}
        />
      );
      expect(screen.queryByRole("img", { name: "Captcha" })).toBeNull();
      expect(
        screen.getByRole("alert").textContent
      ).toContain("The captcha image can't be shown.");
      // Keep the user instance referenced so lint stays quiet.
      void user;
    }
  });

  it("autofocuses the code input on mount", () => {
    render(
      <CaptchaDialog captcha={CAPTCHA} onSubmit={vi.fn()} onCancel={vi.fn()} />
    );
    expect(document.activeElement).toBe(document.getElementById("captcha-code"));
  });

  it("disables Submit for an empty or whitespace-only code", async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn();
    render(
      <CaptchaDialog captcha={CAPTCHA} onSubmit={onSubmit} onCancel={vi.fn()} />
    );
    const submit = screen.getByRole("button", { name: "Submit" }) as HTMLButtonElement;
    expect(submit.disabled).toBe(true);
    await user.type(screen.getByLabelText("Code"), "   ");
    expect(submit.disabled).toBe(true);
    await user.clear(screen.getByLabelText("Code"));
    await user.type(screen.getByLabelText("Code"), "ab12");
    expect(submit.disabled).toBe(false);
  });

  it("submits the trimmed code", async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn().mockResolvedValue(undefined);
    render(
      <CaptchaDialog captcha={CAPTCHA} onSubmit={onSubmit} onCancel={vi.fn()} />
    );
    await user.type(screen.getByLabelText("Code"), " ab12 ");
    await user.click(screen.getByRole("button", { name: "Submit" }));
    expect(onSubmit).toHaveBeenCalledTimes(1);
    expect(onSubmit).toHaveBeenCalledWith("tok-1", "ab12");
  });

  it("removes the code from the DOM while the submit is pending", async () => {
    const user = userEvent.setup();
    const gate = deferred();
    const onSubmit = vi.fn(() => gate.promise);
    render(
      <CaptchaDialog captcha={CAPTCHA} onSubmit={onSubmit} onCancel={vi.fn()} />
    );
    await user.type(screen.getByLabelText("Code"), "ab12");
    await user.click(screen.getByRole("button", { name: "Submit" }));
    await waitFor(() =>
      expect(
        (screen.getByRole("button", { name: "Checking…" }) as HTMLButtonElement)
          .disabled
      ).toBe(true)
    );
    const input = document.getElementById("captcha-code") as HTMLInputElement;
    expect(input.value).toBe("");
    expect(document.body.innerHTML).not.toContain("ab12");
    gate.resolve();
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Submit" })).toBeTruthy()
    );
    expect(document.body.innerHTML).not.toContain("ab12");
  });

  it("logs nothing during a full type-and-submit flow, including a rejection", async () => {
    const user = userEvent.setup();
    const spies = (["log", "info", "warn", "error", "debug"] as const).map(
      (method) => vi.spyOn(console, method)
    );
    const okSubmit = vi.fn().mockResolvedValue(undefined);
    render(
      <CaptchaDialog captcha={CAPTCHA} onSubmit={okSubmit} onCancel={vi.fn()} />
    );
    await user.type(screen.getByLabelText("Code"), "ab12");
    await user.click(screen.getByRole("button", { name: "Submit" }));
    await waitFor(() => expect(okSubmit).toHaveBeenCalled());

    cleanup();
    render(
      <CaptchaDialog
        captcha={CAPTCHA}
        onSubmit={vi.fn().mockRejectedValue(new Error("The captcha was wrong"))}
        onCancel={vi.fn()}
      />
    );
    await user.type(screen.getByLabelText("Code"), "ab12");
    await user.click(screen.getByRole("button", { name: "Submit" }));
    await waitFor(() =>
      expect(screen.getByRole("alert").textContent).toContain(
        "The captcha was wrong"
      )
    );

    for (const spy of spies) {
      for (const call of spy.mock.calls) {
        expect(call.join(" ")).not.toContain("ab12");
      }
    }
  });

  it("shows a rejection message in the alert and empties the input", async () => {
    const user = userEvent.setup();
    render(
      <CaptchaDialog
        captcha={CAPTCHA}
        onSubmit={vi.fn().mockRejectedValue(new Error("The captcha was wrong"))}
        onCancel={vi.fn()}
      />
    );
    await user.type(screen.getByLabelText("Code"), "ab12");
    await user.click(screen.getByRole("button", { name: "Submit" }));
    await waitFor(() =>
      expect(screen.getByRole("alert").textContent).toContain(
        "The captcha was wrong"
      )
    );
    expect(
      (document.getElementById("captcha-code") as HTMLInputElement).value
    ).toBe("");
  });

  it("cancels via the Cancel button, Escape, and overlay clicks, but not dialog clicks", async () => {
    const user = userEvent.setup();
    const onCancel = vi.fn();
    render(
      <CaptchaDialog captcha={CAPTCHA} onSubmit={vi.fn()} onCancel={onCancel} />
    );
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(onCancel).toHaveBeenCalledTimes(1);
    await user.keyboard("{Escape}");
    expect(onCancel).toHaveBeenCalledTimes(2);
    const overlay = document.querySelector(".remove-dialog-overlay") as HTMLElement;
    await user.click(overlay);
    expect(onCancel).toHaveBeenCalledTimes(3);
    const dialog = document.querySelector(".remove-dialog") as HTMLElement;
    await user.click(dialog);
    expect(onCancel).toHaveBeenCalledTimes(3);
  });

  it("shows the cookie hint", () => {
    render(
      <CaptchaDialog captcha={CAPTCHA} onSubmit={vi.fn()} onCancel={vi.fn()} />
    );
    expect(screen.getByText(/paste it into the indexer's Cookie field/)).toBeTruthy();
  });

  it("the component source contains no console calls", () => {
    const source = readFileSync(
      join(dirname(__filename), "indexers", "CaptchaDialog.tsx"),
      "utf8"
    );
    expect(source).not.toMatch(/console\./);
  });
});

describe("CaptchaDialog image gate", () => {
  it.each(["IMAGE/PNG", "image/png; charset=binary"])(
    "renders the image for the valid png content type %s",
    (contentType) => {
      cleanup();
      render(
        <CaptchaDialog
          captcha={{ ...CAPTCHA, content_type: contentType }}
          onSubmit={vi.fn()}
          onCancel={vi.fn()}
        />
      );
      const img = screen.getByRole("img", { name: "Captcha" });
      expect(img.getAttribute("src")).toMatch(/^data:image\/png;base64,/);
    }
  );

  it.each([
    "image/svg+xml; charset=utf-8",
    "image/svg",
    "image/html",
    "text/html",
    "",
  ])(
    "blocks the non-displayable content type %s",
    (contentType) => {
      cleanup();
      render(
        <CaptchaDialog
          captcha={{ ...CAPTCHA, content_type: contentType }}
          onSubmit={vi.fn()}
          onCancel={vi.fn()}
        />
      );
      expect(screen.queryByRole("img", { name: "Captcha" })).toBeNull();
      expect(screen.getByRole("alert").textContent).toContain(
        "The captcha image can't be shown."
      );
    }
  );

  it("normalises a parameter-smuggling content type into a clean src", () => {
    render(
      <CaptchaDialog
        captcha={{ ...CAPTCHA, content_type: "image/png;base64,AAAA" }}
        onSubmit={vi.fn()}
        onCancel={vi.fn()}
      />
    );
    const img = screen.getByRole("img", { name: "Captcha" });
    expect(img.getAttribute("src")).toBe("data:image/png;base64,iVBORw0KGgo=");
    expect(img.getAttribute("src")).not.toContain(";base64,AAAA");
  });

  it("blocks a non-base64 image payload", () => {
    render(
      <CaptchaDialog
        captcha={{ ...CAPTCHA, image_base64: 'AAAA" onerror="x' }}
        onSubmit={vi.fn()}
        onCancel={vi.fn()}
      />
    );
    expect(screen.queryByRole("img", { name: "Captcha" })).toBeNull();
    expect(screen.getByRole("alert").textContent).toContain(
      "The captcha image can't be shown."
    );
  });
});

describe("CaptchaDialog code field", () => {
  it("renders the input as a visible settings field", () => {
    render(
      <CaptchaDialog captcha={CAPTCHA} onSubmit={vi.fn()} onCancel={vi.fn()} />
    );
    const input = screen.getByLabelText("Code");
    expect(input.getAttribute("type")).toBe("text");
    expect(input.className).toContain("settings-field");
  });
});

/**
 * Renders a real opener button; clicking it mounts the dialog (and cancelling
 * it unmounts), so focus-restore behaviour matches production usage.
 */
function OpenableCaptchaDialog() {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" onClick={() => setOpen(true)}>
        Open captcha
      </button>
      {open && (
        <CaptchaDialog
          captcha={CAPTCHA}
          onSubmit={vi.fn()}
          onCancel={() => setOpen(false)}
        />
      )}
    </>
  );
}

describe("CaptchaDialog focus management", () => {
  it("Tab from the last focusable wraps to the first inside the dialog", async () => {
    const user = userEvent.setup();
    render(
      <CaptchaDialog captcha={CAPTCHA} onSubmit={vi.fn()} onCancel={vi.fn()} />
    );
    const input = screen.getByLabelText("Code");
    await user.type(input, "ab12");
    const submit = screen.getByRole("button", { name: "Submit" });
    submit.focus();
    expect(document.activeElement).toBe(submit);
    await user.tab();
    expect(document.activeElement).toBe(input);
    expect(document.activeElement).not.toBe(document.body);
  });

  it("Shift+Tab from the first focusable wraps to the last", async () => {
    const user = userEvent.setup();
    render(
      <CaptchaDialog captcha={CAPTCHA} onSubmit={vi.fn()} onCancel={vi.fn()} />
    );
    const dialog = screen.getByRole("dialog");
    const input = screen.getByLabelText("Code");
    await user.type(input, "ab12");
    const submit = within(dialog).getByRole("button", { name: "Submit" });
    input.focus();
    expect(document.activeElement).toBe(input);
    await user.tab({ shift: true });
    expect(document.activeElement).toBe(submit);
  });

  it("restores focus to the opener when the dialog unmounts", async () => {
    const user = userEvent.setup();
    render(<OpenableCaptchaDialog />);
    const opener = screen.getByRole("button", { name: "Open captcha" });
    opener.focus();
    await user.click(opener);
    expect(document.activeElement).toBe(screen.getByLabelText("Code"));
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(document.activeElement).toBe(opener);
  });
});
