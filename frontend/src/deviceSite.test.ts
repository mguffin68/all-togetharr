import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { describe, expect, it } from "vitest";

// Runs the inline #device-site script from index.html with fake browser
// objects, so device recognition and the installed-app address change are
// tested on the exact code that ships.

const html = readFileSync(join(dirname(__filename), "..", "index.html"), "utf8");
const scriptMatch = /<script id="device-site">([\s\S]*?)<\/script>/.exec(html);
const scriptText = scriptMatch?.[1] ?? "";

const WINDOWS_UA =
  "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36";
const MAC_UA =
  "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36";
const LINUX_UA =
  "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36";
const CROS_UA =
  "Mozilla/5.0 (X11; CrOS x86_64 14541.0.0) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36";
const ANDROID_PHONE_UA =
  "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Mobile Safari/537.36";
const ANDROID_TABLET_UA =
  "Mozilla/5.0 (Linux; Android 14; SM-X710) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36";
const IPHONE_UA =
  "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1";
const ANDROID_TABLET_MOBILE_UA =
  "Mozilla/5.0 (Linux; Android 14; SM-X710) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Mobile Safari/537.36";
const IPAD_UA =
  "Mozilla/5.0 (iPad; CPU OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1";
// Made-up user agent matching both the computer and phone signals, only to
// prove the !computer guard: without it, this would count as a phone.
const COMPUTER_AND_PHONE_UA =
  "Mozilla/5.0 (Windows NT 10.0; Win64; x64; iPhone; CPU iPhone OS 17_0) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Mobile Safari/537.36";

interface Scenario {
  userAgent: string;
  platform: string | undefined;
  maxTouchPoints: number;
  finePointer: boolean;
  displayMode: string;
  pathname: string;
  search: string;
  screenWidth: number;
  screenHeight: number;
  innerWidth: number;
  innerHeight: number;
  matchMediaBehavior?: "normal" | "missing" | "throwing";
  replaceStateThrows?: boolean;
  screenMissing?: boolean;
  storedSite?: string;
  storageThrows?: boolean;
}

const base: Scenario = {
  userAgent: WINDOWS_UA,
  platform: "Win32",
  maxTouchPoints: 0,
  finePointer: true,
  displayMode: "browser",
  pathname: "/m/discover",
  search: "",
  screenWidth: 1280,
  screenHeight: 800,
  innerWidth: 1024,
  innerHeight: 768,
};

const ANDROID_PHONE_PORTRAIT = {
  userAgent: ANDROID_PHONE_UA,
  platform: "Linux armv81",
  maxTouchPoints: 5,
  finePointer: false,
  screenWidth: 412,
  screenHeight: 915,
};
const ANDROID_PHONE_LANDSCAPE = {
  userAgent: ANDROID_PHONE_UA,
  platform: "Linux armv81",
  maxTouchPoints: 5,
  finePointer: false,
  screenWidth: 915,
  screenHeight: 412,
};
const IPHONE = {
  userAgent: IPHONE_UA,
  platform: "iPhone",
  maxTouchPoints: 5,
  finePointer: false,
  screenWidth: 390,
  screenHeight: 844,
};

function runScript(overrides: Partial<Scenario> = {}) {
  const scenario: Scenario = { ...base, ...overrides };
  const links: Array<{ rel?: string; href?: string }> = [];
  const replaced: string[] = [];
  const htmlAttributes: Record<string, string> = {};
  const storage = new Map<string, string>();
  if (scenario.storedSite !== undefined) {
    storage.set("all-togetharr.site", scenario.storedSite);
  }

  const fakeDocument = {
    head: {
      appendChild(el: { rel?: string; href?: string }) {
        links.push(el);
      },
    },
    createElement() {
      return {} as { rel?: string; href?: string };
    },
    documentElement: {
      setAttribute(name: string, value: string) {
        htmlAttributes[name] = String(value);
      },
    },
  };
  const fakeScreen = scenario.screenMissing
    ? undefined
    : { width: scenario.screenWidth, height: scenario.screenHeight };
  const fakeSessionStorage = {
    getItem(key: string) {
      if (scenario.storageThrows) {
        throw new Error("sessionStorage unavailable");
      }
      return storage.get(key) ?? null;
    },
    setItem(key: string, value: string) {
      if (scenario.storageThrows) {
        throw new Error("sessionStorage unavailable");
      }
      storage.set(key, String(value));
    },
    removeItem(key: string) {
      if (scenario.storageThrows) {
        throw new Error("sessionStorage unavailable");
      }
      storage.delete(key);
    },
  };
  // The fake looks at the query text: a pointer query matches only when that
  // pointer is the main one, and a display-mode query matches only when the
  // mode in use is one of the modes listed in the query.
  const fakeMatchMedia = (query: string) => {
    if (scenario.matchMediaBehavior === "throwing") {
      throw new Error("matchMedia unavailable");
    }
    let matches = false;
    if (query.includes("(pointer:")) {
      if (query.includes("(pointer: fine)")) {
        matches = scenario.finePointer;
      } else if (query.includes("(pointer: coarse)")) {
        matches = !scenario.finePointer;
      }
    } else if (query.includes("(display-mode:")) {
      matches = query.includes(`(display-mode: ${scenario.displayMode})`);
    }
    return { matches };
  };
  const fakeNavigator = {
    userAgent: scenario.userAgent,
    platform: scenario.platform,
    maxTouchPoints: scenario.maxTouchPoints,
  };
  const fakeLocation = { pathname: scenario.pathname, search: scenario.search };
  const fakeHistory = {
    replaceState: (_state: unknown, _title: unknown, url?: string | URL | null) => {
      if (scenario.replaceStateThrows) {
        throw new Error("replaceState unavailable");
      }
      replaced.push(String(url ?? ""));
    },
  };

  const run = new Function(
    "navigator",
    "matchMedia",
    "location",
    "history",
    "document",
    "screen",
    "sessionStorage",
    "innerWidth",
    "innerHeight",
    scriptText,
  );
  run(
    fakeNavigator,
    scenario.matchMediaBehavior === "missing" ? undefined : fakeMatchMedia,
    fakeLocation,
    fakeHistory,
    fakeDocument,
    fakeScreen,
    fakeSessionStorage,
    scenario.innerWidth,
    scenario.innerHeight,
  );
  return { links, replaced, htmlAttributes, stored: Object.fromEntries(storage) };
}

describe("the #device-site script in index.html", () => {
  it("exists and comes before the phone manifest link", () => {
    expect(scriptMatch).not.toBeNull();
    expect(html.indexOf('id="device-site"')).toBeGreaterThanOrEqual(0);
    expect(html.indexOf('id="device-site"')).toBeLessThan(
      html.indexOf('href="/manifest.webmanifest"'),
    );
  });

  it.each([
    ["Windows", { userAgent: WINDOWS_UA, platform: "Win32", maxTouchPoints: 0, finePointer: true }],
    [
      "Windows with 10 touch points and a coarse pointer",
      { userAgent: WINDOWS_UA, platform: "Win32", maxTouchPoints: 10, finePointer: false },
    ],
    ["Mac with 0 touch points", { userAgent: MAC_UA, platform: "MacIntel", maxTouchPoints: 0, finePointer: true }],
    [
      "Linux with 0 touch points",
      { userAgent: LINUX_UA, platform: "Linux x86_64", maxTouchPoints: 0, finePointer: false },
    ],
    [
      "Linux with 10 touch points and a fine pointer",
      { userAgent: LINUX_UA, platform: "Linux x86_64", maxTouchPoints: 10, finePointer: true },
    ],
    [
      "Linux with touch and a fine pointer on platform Linux i686",
      { userAgent: LINUX_UA, platform: "Linux i686", maxTouchPoints: 5, finePointer: true },
    ],
    [
      "Linux on platform Linux aarch64 with 0 touch points",
      { userAgent: LINUX_UA, platform: "Linux aarch64", maxTouchPoints: 0, finePointer: false },
    ],
    ["ChromeOS", { userAgent: CROS_UA, platform: "Linux x86_64", maxTouchPoints: 0, finePointer: true }],
  ])("a computer (%s) gets the desktop manifest link", (_name, overrides) => {
    const { links, replaced } = runScript(overrides);
    expect(links).toEqual([{ rel: "manifest", href: "/desktop.webmanifest" }]);
    // A browser tab keeps the address it was given.
    expect(replaced).toEqual([]);
  });

  it.each([
    [
      "Android phone",
      { userAgent: ANDROID_PHONE_UA, platform: "Linux armv81", maxTouchPoints: 5, finePointer: false },
    ],
    ["iPhone", { userAgent: IPHONE_UA, platform: "iPhone", maxTouchPoints: 5, finePointer: false }],
    [
      "Android tablet",
      { userAgent: ANDROID_TABLET_UA, platform: "Linux armv81", maxTouchPoints: 10, finePointer: false },
    ],
    [
      "Android device on platform Linux x86_64 with touch and a fine pointer",
      { userAgent: ANDROID_PHONE_UA, platform: "Linux x86_64", maxTouchPoints: 5, finePointer: true },
    ],
    [
      "Linux with touch and a fine pointer and an empty platform",
      { userAgent: LINUX_UA, platform: "", maxTouchPoints: 10, finePointer: true },
    ],
    [
      "Linux with touch and a fine pointer and a missing platform",
      { userAgent: LINUX_UA, platform: undefined, maxTouchPoints: 10, finePointer: true },
    ],
    [
      "Linux with touch and a fine pointer and an unknown platform",
      { userAgent: LINUX_UA, platform: "Linux mystery", maxTouchPoints: 10, finePointer: true },
    ],
    [
      "Linux user agent, platform Linux armv81, touch and a fine pointer",
      { userAgent: LINUX_UA, platform: "Linux armv81", maxTouchPoints: 10, finePointer: true },
    ],
    [
      "Linux user agent, platform Linux x86_64, touch and a coarse pointer",
      { userAgent: LINUX_UA, platform: "Linux x86_64", maxTouchPoints: 10, finePointer: false },
    ],
    [
      "Mac user agent with 5 touch points",
      { userAgent: MAC_UA, platform: "MacIntel", maxTouchPoints: 5, finePointer: false },
    ],
  ])("not a computer (%s): no link and no address change, even installed at /m/discover", (_name, overrides) => {
    const { links, replaced } = runScript({ ...overrides, displayMode: "standalone", pathname: "/m/discover" });
    expect(links).toEqual([]);
    expect(replaced).toEqual([]);
  });

  it.each(["/m", "/m/discover", "/m/library"])(
    "on a computer installed at %s, the address becomes /",
    (pathname) => {
      const { links, replaced } = runScript({ displayMode: "standalone", pathname });
      expect(links).toEqual([{ rel: "manifest", href: "/desktop.webmanifest" }]);
      expect(replaced).toEqual(["/"]);
    },
  );

  it.each(["standalone", "minimal-ui", "window-controls-overlay"])(
    "on a computer in %s display mode at /m/discover, the address becomes /",
    (displayMode) => {
      const { replaced } = runScript({ displayMode, pathname: "/m/discover" });
      expect(replaced).toEqual(["/"]);
    },
  );

  it.each(["/", "/movies", "/library"])(
    "on a computer installed at %s, the address is unchanged",
    (pathname) => {
      const { replaced } = runScript({ displayMode: "standalone", pathname });
      expect(replaced).toEqual([]);
    },
  );

  it("in a browser tab at /m/discover on a computer, the address is unchanged", () => {
    const { links, replaced } = runScript({ displayMode: "browser", pathname: "/m/discover" });
    expect(links).toEqual([{ rel: "manifest", href: "/desktop.webmanifest" }]);
    expect(replaced).toEqual([]);
  });

  it("full screen in a tab at /m/discover on a computer, the address is unchanged", () => {
    const { replaced } = runScript({ displayMode: "fullscreen", pathname: "/m/discover" });
    expect(replaced).toEqual([]);
  });

  it("Linux aarch64 with 0 touch points installed at /m/discover opens /", () => {
    const { links, replaced } = runScript({
      userAgent: LINUX_UA,
      platform: "Linux aarch64",
      maxTouchPoints: 0,
      finePointer: false,
      displayMode: "standalone",
      pathname: "/m/discover",
    });
    expect(links).toEqual([{ rel: "manifest", href: "/desktop.webmanifest" }]);
    expect(replaced).toEqual(["/"]);
  });

  it.each([
    ["matchMedia is missing", "missing" as const],
    ["matchMedia throws", "throwing" as const],
  ])("no error leaves the script when %s while choosing a Linux touch computer", (_name, matchMediaBehavior) => {
    expect(() => {
      const { links, replaced } = runScript({
        userAgent: LINUX_UA,
        platform: "Linux x86_64",
        maxTouchPoints: 10,
        finePointer: true,
        displayMode: "standalone",
        pathname: "/m/discover",
        matchMediaBehavior,
      });
      expect(links).toEqual([]);
      expect(replaced).toEqual([]);
    }).not.toThrow();
  });

  it.each([
    ["matchMedia is missing", "missing" as const],
    ["matchMedia throws", "throwing" as const],
  ])("no error leaves the script when %s at the display-mode check, and the desktop link stays", (_name, matchMediaBehavior) => {
    expect(() => {
      const { links, replaced } = runScript({
        displayMode: "standalone",
        pathname: "/m/discover",
        matchMediaBehavior,
      });
      expect(links).toEqual([{ rel: "manifest", href: "/desktop.webmanifest" }]);
      expect(replaced).toEqual([]);
    }).not.toThrow();
  });

  it("no error leaves the script when replaceState throws, and the desktop link stays", () => {
    expect(() => {
      const { links, replaced } = runScript({
        displayMode: "standalone",
        pathname: "/m/discover",
        replaceStateThrows: true,
      });
      expect(links).toEqual([{ rel: "manifest", href: "/desktop.webmanifest" }]);
      expect(replaced).toEqual([]);
    }).not.toThrow();
  });

  const phoneDevices = [
    ["Android phone portrait", ANDROID_PHONE_PORTRAIT],
    ["Android phone landscape", ANDROID_PHONE_LANDSCAPE],
    ["iPhone", IPHONE],
  ] as const;

  const movedAddresses = [
    ["/", "/m/discover"],
    ["/discover", "/m/discover"],
    ["/discover/", "/m/discover"],
    ["/library", "/m/library"],
    ["/library/", "/m/library"],
    ["/movies", "/m/library"],
    ["/movies/", "/m/library"],
  ] as const;

  it.each(phoneDevices.flatMap(([deviceName, device]) =>
    movedAddresses.map(([pathname, expected]) => [deviceName, device, pathname, expected] as const),
  ))("%s at %s moves to %s and sets data-phone", (_deviceName, device, pathname, expected) => {
    const { links, replaced, htmlAttributes, stored } = runScript({ ...device, pathname });
    expect(replaced).toEqual([expected]);
    expect(htmlAttributes).toEqual({ "data-phone": "" });
    expect(links).toEqual([]);
    expect(stored).toEqual({});
  });

  it.each(
    phoneDevices.flatMap(([deviceName, device]) =>
      [
        "/titles/5",
        "/search",
        "/discover/some-row",
        "/settings",
        "/setup",
        "/queue",
        "/account",
        "/m/discover",
        "/m/library",
        "/movies/add",
      ].map((pathname) => [deviceName, device, pathname] as const),
    ),
  )("%s at %s stays on the desktop address but is marked as a phone", (_deviceName, device, pathname) => {
    const { replaced, htmlAttributes } = runScript({ ...device, pathname });
    expect(replaced).toEqual([]);
    expect(htmlAttributes).toEqual({ "data-phone": "" });
  });

  it("a phone at /library keeps q, type and status, encoded, and drops page, view and sort", () => {
    const { replaced, htmlAttributes } = runScript({
      ...ANDROID_PHONE_PORTRAIT,
      pathname: "/library",
      search: "?q=a%26b&type=movie&status=available&page=3&view=list&sort=title&page_size=50",
    });
    expect(replaced).toEqual(["/m/library?q=a%26b&type=movie&status=available"]);
    expect(htmlAttributes).toEqual({ "data-phone": "" });
  });

  it("a phone at /library passes status=missing on as it is", () => {
    const { replaced } = runScript({
      ...IPHONE,
      pathname: "/library",
      search: "?status=missing",
    });
    expect(replaced).toEqual(["/m/library?status=missing"]);
  });

  const notPhoneDevices = [
    [
      "Android tablet",
      {
        userAgent: ANDROID_TABLET_UA,
        platform: "Linux armv81",
        maxTouchPoints: 10,
        finePointer: false,
        screenWidth: 800,
        screenHeight: 1280,
      },
    ],
    [
      "Android tablet that says Mobile with a large screen",
      {
        userAgent: ANDROID_TABLET_MOBILE_UA,
        platform: "Linux armv81",
        maxTouchPoints: 10,
        finePointer: false,
        screenWidth: 800,
        screenHeight: 1280,
      },
    ],
    [
      "Android without Mobile on a small screen",
      {
        userAgent: ANDROID_TABLET_UA,
        platform: "Linux armv81",
        maxTouchPoints: 5,
        finePointer: false,
        screenWidth: 412,
        screenHeight: 915,
      },
    ],
    [
      "iPad user agent with 5 touch points",
      {
        userAgent: IPAD_UA,
        platform: "iPad",
        maxTouchPoints: 5,
        finePointer: false,
        screenWidth: 820,
        screenHeight: 1180,
      },
    ],
    [
      "iPad claiming to be a Mac with 5 touch points",
      {
        userAgent: MAC_UA,
        platform: "MacIntel",
        maxTouchPoints: 5,
        finePointer: false,
        screenWidth: 820,
        screenHeight: 1180,
      },
    ],
    [
      "phone in desktop-site mode claiming Linux",
      {
        userAgent: LINUX_UA,
        platform: "Linux x86_64",
        maxTouchPoints: 5,
        finePointer: false,
        screenWidth: 412,
        screenHeight: 915,
      },
    ],
    [
      "phone in desktop-site mode claiming a Mac",
      {
        userAgent: MAC_UA,
        platform: "MacIntel",
        maxTouchPoints: 5,
        finePointer: false,
        screenWidth: 390,
        screenHeight: 844,
      },
    ],
    [
      "Windows with a 400 px screen",
      {
        userAgent: WINDOWS_UA,
        platform: "Win32",
        maxTouchPoints: 0,
        finePointer: true,
        screenWidth: 400,
        screenHeight: 800,
      },
    ],
  ] as const;

  it.each(
    notPhoneDevices.flatMap(([deviceName, device]) =>
      ["/", "/library"].map((pathname) => [deviceName, device, pathname] as const),
    ),
  )("not a phone (%s) at %s: no address change and no data-phone", (_deviceName, device, pathname) => {
    const { replaced, htmlAttributes, stored } = runScript({ ...device, pathname });
    expect(replaced).toEqual([]);
    expect(htmlAttributes).toEqual({});
    expect(stored).toEqual({});
  });

  it("a made-up user agent matching both computer and phone is a computer, not a phone", () => {
    const { links, replaced, htmlAttributes } = runScript({
      userAgent: COMPUTER_AND_PHONE_UA,
      platform: "Win32",
      maxTouchPoints: 5,
      finePointer: true,
      screenWidth: 412,
      screenHeight: 915,
      pathname: "/",
    });
    expect(links).toEqual([{ rel: "manifest", href: "/desktop.webmanifest" }]);
    expect(replaced).toEqual([]);
    expect(htmlAttributes).toEqual({});
  });

  it("on a phone, /?site=desktop stores desktop, cleans the address and marks the phone", () => {
    const { replaced, htmlAttributes, stored } = runScript({
      ...ANDROID_PHONE_PORTRAIT,
      pathname: "/",
      search: "?site=desktop",
    });
    expect(replaced).toEqual(["/"]);
    expect(htmlAttributes).toEqual({ "data-phone": "" });
    expect(stored).toEqual({ "all-togetharr.site": "desktop" });
  });

  it.each([
    [
      "a computer",
      { userAgent: WINDOWS_UA, platform: "Win32", maxTouchPoints: 0, finePointer: true },
    ],
    [
      "an Android tablet",
      {
        userAgent: ANDROID_TABLET_UA,
        platform: "Linux armv81",
        maxTouchPoints: 10,
        finePointer: false,
        screenWidth: 800,
        screenHeight: 1280,
      },
    ],
  ])("on %s, /?site=desktop cleans the address and stores nothing", (_name, device) => {
    const { replaced, htmlAttributes, stored } = runScript({
      ...device,
      pathname: "/",
      search: "?site=desktop",
    });
    expect(replaced).toEqual(["/"]);
    expect(htmlAttributes).toEqual({});
    expect(stored).toEqual({});
  });

  it.each(phoneDevices)(
    "%s at /library?site=desktop moves to /m/library and stores nothing",
    (_deviceName, device) => {
      const { replaced, htmlAttributes, stored } = runScript({
        ...device,
        pathname: "/library",
        search: "?site=desktop",
      });
      expect(replaced).toEqual(["/m/library"]);
      expect(htmlAttributes).toEqual({ "data-phone": "" });
      expect(stored).toEqual({});
    },
  );

  it.each(phoneDevices)(
    "%s at /?site=desktop&x=1 moves to /m/discover and stores nothing",
    (_deviceName, device) => {
      const { replaced, htmlAttributes, stored } = runScript({
        ...device,
        pathname: "/",
        search: "?site=desktop&x=1",
      });
      expect(replaced).toEqual(["/m/discover"]);
      expect(htmlAttributes).toEqual({ "data-phone": "" });
      expect(stored).toEqual({});
    },
  );

  it.each(phoneDevices.flatMap(([deviceName, device]) =>
    ["/", "/discover", "/library"].map((pathname) => [deviceName, device, pathname] as const),
  ))("%s with the desktop choice stored does not move at %s", (_deviceName, device, pathname) => {
    const { replaced, htmlAttributes, stored } = runScript({
      ...device,
      pathname,
      storedSite: "desktop",
    });
    expect(replaced).toEqual([]);
    expect(htmlAttributes).toEqual({ "data-phone": "" });
    expect(stored).toEqual({ "all-togetharr.site": "desktop" });
  });

  it.each(
    phoneDevices.flatMap(([deviceName, device]) =>
      [
        ["/", "/m/discover"],
        ["/library", "/m/library"],
      ].map(([pathname, expected]) => [deviceName, device, pathname, expected] as const),
    ),
  )("%s with another stored word still moves at %s to %s", (_deviceName, device, pathname, expected) => {
    const { replaced, htmlAttributes, stored } = runScript({
      ...device,
      pathname,
      storedSite: "other",
    });
    expect(replaced).toEqual([expected]);
    expect(htmlAttributes).toEqual({ "data-phone": "" });
    expect(stored).toEqual({ "all-togetharr.site": "other" });
  });

  it("no error leaves the script when sessionStorage throws on a phone, and data-phone was set", () => {
    expect(() => {
      const { replaced, htmlAttributes } = runScript({
        ...ANDROID_PHONE_PORTRAIT,
        pathname: "/",
        storageThrows: true,
      });
      expect(replaced).toEqual([]);
      expect(htmlAttributes).toEqual({ "data-phone": "" });
    }).not.toThrow();
  });

  it("no error leaves the script when sessionStorage throws while storing on a phone, and data-phone was set", () => {
    expect(() => {
      const { replaced, htmlAttributes } = runScript({
        ...ANDROID_PHONE_PORTRAIT,
        pathname: "/",
        search: "?site=desktop",
        storageThrows: true,
      });
      expect(replaced).toEqual([]);
      expect(htmlAttributes).toEqual({ "data-phone": "" });
    }).not.toThrow();
  });

  it("no error leaves the script when sessionStorage throws on a computer, and the desktop link stays", () => {
    expect(() => {
      const { links, replaced, htmlAttributes } = runScript({
        displayMode: "standalone",
        pathname: "/m/discover",
        storageThrows: true,
      });
      expect(links).toEqual([{ rel: "manifest", href: "/desktop.webmanifest" }]);
      expect(replaced).toEqual(["/"]);
      expect(htmlAttributes).toEqual({});
    }).not.toThrow();
  });

  it("no error leaves the script when screen is missing for an Android phone", () => {
    expect(() => {
      const { links, replaced, htmlAttributes } = runScript({
        ...ANDROID_PHONE_PORTRAIT,
        pathname: "/",
        screenMissing: true,
      });
      expect(links).toEqual([]);
      expect(replaced).toEqual([]);
      expect(htmlAttributes).toEqual({});
    }).not.toThrow();
  });

  it("no error leaves the script when screen is missing on a computer, and the desktop link stays", () => {
    expect(() => {
      const { links, replaced, htmlAttributes } = runScript({
        displayMode: "standalone",
        pathname: "/m/discover",
        screenMissing: true,
      });
      expect(links).toEqual([{ rel: "manifest", href: "/desktop.webmanifest" }]);
      expect(replaced).toEqual(["/"]);
      expect(htmlAttributes).toEqual({});
    }).not.toThrow();
  });
});
