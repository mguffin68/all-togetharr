import { createHash } from "node:crypto";
import { existsSync, readdirSync, readFileSync } from "node:fs";
import { join, relative } from "node:path";
import { fileURLToPath } from "node:url";
import type { Plugin, ResolvedConfig } from "vite";

const DEV_SW = `self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));
`;

const PRECACHE_EXTENSIONS = /\.(?:js|css|woff2)$/i;

function listPublicPwaFiles(publicDir: string): string[] {
  if (!publicDir || !existsSync(publicDir)) return [];
  const files: string[] = [];

  const manifestPath = join(publicDir, "manifest.webmanifest");
  if (existsSync(manifestPath)) {
    files.push(manifestPath);
  }

  const iconsDir = join(publicDir, "icons");
  if (existsSync(iconsDir)) {
    for (const entry of readdirSync(iconsDir, { withFileTypes: true })) {
      if (entry.isFile() && entry.name.toLowerCase().endsWith(".png")) {
        files.push(join(iconsDir, entry.name));
      }
    }
  }

  return files.sort();
}

export function pwaServiceWorkerPlugin(): Plugin {
  let resolvedConfig: ResolvedConfig | null = null;

  return {
    name: "all-togetharr-pwa-sw",
    enforce: "post",
    configResolved(config) {
      resolvedConfig = config;
    },
    configureServer(server) {
      server.middlewares.use((req, res, next) => {
        const pathname = (req.url ?? "").split("?")[0];
        if (pathname !== "/sw.js") {
          next();
          return;
        }
        res.statusCode = 200;
        res.setHeader("Content-Type", "application/javascript; charset=utf-8");
        res.setHeader("Cache-Control", "no-cache, no-store, must-revalidate");
        res.end(DEV_SW);
      });
    },
    generateBundle(_options, bundle) {
      const templatePath = fileURLToPath(new URL("./sw.template.js", import.meta.url));
      const template = readFileSync(templatePath, "utf-8");

      const hash = createHash("sha256");
      hash.update("template\0");
      hash.update(template);
      hash.update("\0");

      const precacheUrls = new Set<string>();
      const entries: Array<{ url: string; content: string | Uint8Array }> = [];

      for (const [fileName, item] of Object.entries(bundle)) {
        const normalized = fileName.replace(/\\/g, "/");
        if (normalized === "sw.js") continue;

        const isIndex = normalized === "index.html";
        const isPrecachedBundle = PRECACHE_EXTENSIONS.test(normalized);
        if (!isIndex && !isPrecachedBundle) continue;

        const content = item.type === "chunk" ? item.code : item.source;
        entries.push({ url: `/${normalized}`, content });
      }

      const publicDir = resolvedConfig?.publicDir ?? "";
      for (const diskPath of listPublicPwaFiles(publicDir)) {
        const rel = relative(publicDir, diskPath).replace(/\\/g, "/");
        const url = `/${rel}`;
        if (!entries.some((e) => e.url === url)) {
          entries.push({ url, content: readFileSync(diskPath) });
        }
      }

      entries.sort((a, b) => a.url.localeCompare(b.url));

      for (const entry of entries) {
        precacheUrls.add(entry.url);
        hash.update(entry.url);
        hash.update("\0");
        hash.update(entry.content);
        hash.update("\0");
      }

      const buildHash = hash.digest("hex").slice(0, 12);
      const cacheName = `all-togetharr-shell-${buildHash}`;
      const sortedUrls = Array.from(precacheUrls).sort();

      const source = template
        .replace("__CACHE_NAME__", JSON.stringify(cacheName))
        .replace("__PRECACHE_URLS__", JSON.stringify(sortedUrls, null, 2));

      this.emitFile({
        type: "asset",
        fileName: "sw.js",
        source,
      });
    },
  };
}
