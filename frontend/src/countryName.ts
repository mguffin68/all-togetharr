/**
 * Small helpers for ISO country codes.
 *
 * The backend stores a two-letter ISO 3166-1 alpha-2 code (the first entry of
 * TMDB's `origin_country`). The UI shows the full English name where it can
 * and falls back to the code itself so a stored value is never lost.
 */

const regionNames = (() => {
  try {
    return new Intl.DisplayNames(["en"], { type: "region" });
  } catch {
    return null;
  }
})();

/** Full English country name for a code, or the upper-cased code when unknown. */
export function countryName(code: string): string {
  const upper = code.trim().toUpperCase();
  if (upper === "") return "";
  try {
    const name = regionNames?.of(upper);
    if (name && name !== upper) return name;
  } catch {
    /* Intl throws a RangeError for malformed tags. */
  }
  return upper;
}

/** Regional-indicator flag emoji for a two-letter code ("" when it is not one). */
export function flagEmoji(code: string): string {
  const upper = code.trim().toUpperCase();
  if (!/^[A-Z]{2}$/.test(upper)) return "";
  return String.fromCodePoint(
    ...[...upper].map((letter) => 0x1f1e6 + letter.charCodeAt(0) - 65),
  );
}
