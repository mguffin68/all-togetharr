import { countryName } from "../countryName";

const FLAG_FILES = import.meta.glob<string>(
  "../../node_modules/flag-icons/flags/4x3/??.svg",
  { query: "?url&no-inline", import: "default", eager: true, exhaustive: true },
);

const FLAG_URLS: Record<string, string> = {};
for (const [path, url] of Object.entries(FLAG_FILES)) {
  const code = path.slice(path.lastIndexOf("/") + 1, -4).toUpperCase();
  if (code === "XX") continue;
  FLAG_URLS[code] = url;
}

export function CountryFlag({ code }: { code: string | null | undefined }) {
  const upper = (code ?? "").trim().toUpperCase();
  const name = upper === "" ? "" : countryName(upper);
  const src = FLAG_URLS[upper];
  if (!src || name === "") {
    return (
      <span
        className="peer-flag peer-flag--unknown"
        role="img"
        aria-label="Unknown country"
        title="Unknown country"
      />
    );
  }
  return (
    <img
      className="peer-flag"
      src={src}
      alt={name}
      title={name}
      width={20}
      height={15}
    />
  );
}
