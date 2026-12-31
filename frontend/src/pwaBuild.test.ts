import { existsSync, readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";

const DIST_DIR = resolve(process.cwd(), "dist");

function readPngHeader(filePath: string) {
  const buf = readFileSync(filePath);
  expect(buf.subarray(0, 8).equals(Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]))).toBe(true);
  const width = buf.readUInt32BE(16);
  const height = buf.readUInt32BE(20);
  const bitDepth = buf.readUInt8(24);
  const colorType = buf.readUInt8(25);
  return { width, height, bitDepth, colorType };
}

describe("built PWA artifacts in dist/", () => {
  it("emits a valid manifest.webmanifest scoped to /m/", () => {
    const manifestPath = resolve(DIST_DIR, "manifest.webmanifest");
    expect(existsSync(manifestPath)).toBe(true);
    const manifest = JSON.parse(readFileSync(manifestPath, "utf-8"));

    expect(manifest).toMatchObject({
      id: "/m/",
      name: "All-Togetharr",
      short_name: "All-Togetharr",
      start_url: "/m/discover",
      scope: "/m/",
      display: "standalone",
      orientation: "portrait",
      background_color: "#f4f5f2",
      theme_color: "#12306b",
    });

    expect(manifest.icons).toEqual([
      { src: "/icons/icon-192.png", sizes: "192x192", type: "image/png", purpose: "any" },
      { src: "/icons/icon-512.png", sizes: "512x512", type: "image/png", purpose: "any" },
      { src: "/icons/icon-maskable-512.png", sizes: "512x512", type: "image/png", purpose: "maskable" },
    ]);
  });

  it("emits a desktop.webmanifest for computers with the same id and icons as the phone manifest", () => {
    const desktopPath = resolve(DIST_DIR, "desktop.webmanifest");
    expect(existsSync(desktopPath)).toBe(true);
    const desktop = JSON.parse(readFileSync(desktopPath, "utf-8"));
    const phone = JSON.parse(readFileSync(resolve(DIST_DIR, "manifest.webmanifest"), "utf-8"));

    expect(desktop).toMatchObject({
      id: "/m/",
      name: "All-Togetharr",
      short_name: "All-Togetharr",
      description: "Manage your All-Togetharr media library.",
      start_url: "/",
      scope: "/",
      display: "standalone",
      background_color: "#f4f5f2",
      theme_color: "#12306b",
    });
    expect(desktop).not.toHaveProperty("orientation");
    expect(desktop.id).toBe(phone.id);
    expect(desktop.icons).toEqual(phone.icons);
  });

  it("emits index.html with the device-site script before the phone manifest link", () => {
    const html = readFileSync(resolve(DIST_DIR, "index.html"), "utf-8");
    expect(html).toContain('id="device-site"');
    expect(html.indexOf('id="device-site"')).toBeLessThan(
      html.indexOf('href="/manifest.webmanifest"'),
    );
  });

  it("emits opaque 8-bit RGB PNG icons with matching dimensions", () => {
    const expected: Array<[string, number, number]> = [
      ["icons/icon-192.png", 192, 192],
      ["icons/icon-512.png", 512, 512],
      ["icons/icon-maskable-512.png", 512, 512],
      ["icons/apple-touch-icon.png", 180, 180],
    ];

    for (const [rel, width, height] of expected) {
      const fullPath = resolve(DIST_DIR, rel);
      expect(existsSync(fullPath)).toBe(true);
      expect(readPngHeader(fullPath)).toEqual({
        width,
        height,
        bitDepth: 8,
        colorType: 2,
      });
    }
  });

  it("emits index.html with PWA and iOS installability metadata", () => {
    const html = readFileSync(resolve(DIST_DIR, "index.html"), "utf-8");
    expect(html).toContain("viewport-fit=cover");
    expect(html).toContain('rel="manifest" href="/manifest.webmanifest"');
    expect(html).toContain('name="theme-color" content="#12306b" media="(prefers-color-scheme: light)"');
    expect(html).toContain('name="theme-color" content="#0e1e42" media="(prefers-color-scheme: dark)"');
    expect(html).toContain('name="mobile-web-app-capable" content="yes"');
    expect(html).toContain('name="apple-mobile-web-app-capable" content="yes"');
    expect(html).toContain('name="apple-mobile-web-app-status-bar-style" content="default"');
    expect(html).toContain('name="apple-mobile-web-app-title" content="All-Togetharr"');
    expect(html).toContain('rel="apple-touch-icon" sizes="180x180" href="/icons/apple-touch-icon.png"');
    expect(html).toContain('rel="icon" type="image/png" sizes="192x192" href="/icons/icon-192.png"');
  });

  it("emits sw.js with build hash, precache list, API bypass, offline/5xx fallback, and cache eviction", () => {
    const swPath = resolve(DIST_DIR, "sw.js");
    expect(existsSync(swPath)).toBe(true);
    const sw = readFileSync(swPath, "utf-8");

    expect(sw).not.toContain("__CACHE_NAME__");
    expect(sw).not.toContain("__PRECACHE_URLS__");
    expect(sw).toMatch(/const CACHE_NAME = "all-togetharr-shell-[0-9a-f]{12}";/);

    const listMatch = sw.match(/const PRECACHE_URLS = (\[[\s\S]*?\]);/);
    expect(listMatch).not.toBeNull();
    const precacheUrls: string[] = JSON.parse(listMatch![1]);

    expect(precacheUrls).toContain("/index.html");
    expect(precacheUrls).toContain("/manifest.webmanifest");
    expect(precacheUrls).toContain("/icons/icon-192.png");
    expect(precacheUrls).toContain("/icons/icon-512.png");
    expect(precacheUrls).toContain("/icons/icon-maskable-512.png");
    expect(precacheUrls).toContain("/icons/apple-touch-icon.png");
    expect(precacheUrls.some((u) => u.startsWith("/assets/") && u.endsWith(".js"))).toBe(true);
    expect(precacheUrls.some((u) => u.startsWith("/assets/") && u.endsWith(".css"))).toBe(true);
    expect(precacheUrls.some((u) => u.endsWith(".woff2"))).toBe(true);

    // Every precached URL exists in dist/
    for (const url of precacheUrls) {
      expect(existsSync(resolve(DIST_DIR, url.slice(1)))).toBe(true);
    }

    // Install awaits reload precache and res.ok before skipWaiting
    expect(sw).toContain('cache: "reload"');
    expect(sw).toContain("if (!res.ok)");
    expect(sw).toContain("await self.skipWaiting()");
    expect(sw.indexOf("cache.put(url, res)")).toBeLessThan(sw.indexOf("await self.skipWaiting()"));

    // Activate evicts older shell caches and claims clients
    expect(sw).toContain('key.startsWith(CACHE_PREFIX) && key !== CACHE_NAME');
    expect(sw).toContain("await self.clients.claim()");

    // API bypass + network-first navigation with 5xx/offline fallback
    expect(sw).toContain('pathname === "/api" || pathname.startsWith("/api/")');
    expect(sw).toContain('if (isApiPath(url.pathname)) return;');
    expect(sw).toContain('cache: "no-cache"');
    expect(sw).toContain("if (res.status >= 500)");
    expect(sw).toContain('cache.match("/index.html")');
    expect(sw).not.toContain("third-party-licenses.txt");
  });

  it("emits third-party-licenses.txt with all bundled runtime dependency licenses", () => {
    const licensePath = resolve(DIST_DIR, "third-party-licenses.txt");
    expect(existsSync(licensePath)).toBe(true);
    const text = readFileSync(licensePath, "utf-8");

    for (const name of [
      "react",
      "react-dom",
      "react-router",
      "scheduler",
      "@tanstack/query-core",
      "@tanstack/react-query",
      "@fontsource/barlow",
      "flag-icons",
    ]) {
      expect(text).toContain(`## ${name} - `);
    }
  });
});
