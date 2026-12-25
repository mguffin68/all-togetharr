import { countryName } from "../countryName";

/**
 * Static pick lists for the Discover settings rows.
 *
 * TMDB has no country-list or language-list endpoint, so these are plain
 * frontend data. The backend validates the format of whatever it is sent, so
 * a stored code that is not listed here is still shown by the rows.
 */

export interface DiscoverOption {
  value: string;
  label: string;
}

/** Matches MAX_DISCOVER_LANGUAGES in the backend settings routes. */
export const MAX_DISCOVER_LANGUAGES = 5;

// ISO 3166-1 alpha-2 codes (the names come from Intl.DisplayNames).
const COUNTRY_CODES = `
AD AE AF AG AI AL AM AO AQ AR AS AT AU AW AX AZ BA BB BD BE BF BG BH BI BJ BL BM BN BO BQ BR BS
BT BV BW BY BZ CA CC CD CF CG CH CI CK CL CM CN CO CR CU CV CW CX CY CZ DE DJ DK DM DO DZ EC EE
EG EH ER ES ET FI FJ FK FM FO FR GA GB GD GE GF GG GH GI GL GM GN GP GQ GR GS GT GU GW GY HK HM
HN HR HT HU ID IE IL IM IN IO IQ IR IS IT JE JM JO JP KE KG KH KI KM KN KP KR KW KY KZ LA LB LC
LI LK LR LS LT LU LV LY MA MC MD ME MF MG MH MK ML MM MN MO MP MQ MR MS MT MU MV MW MX MY MZ NA
NC NE NF NG NI NL NO NP NR NU NZ OM PA PE PF PG PH PK PL PM PN PR PS PT PW PY QA RE RO RS RU RW
SA SB SC SD SE SG SH SI SJ SK SL SM SN SO SR SS ST SV SX SY SZ TC TD TF TG TH TJ TK TL TM TN TO
TR TT TV TW TZ UA UG UM US UY UZ VA VC VE VG VI VN VU WF WS YE YT ZA ZM ZW
`
  .trim()
  .split(/\s+/);

export const COUNTRY_OPTIONS: DiscoverOption[] = COUNTRY_CODES.map((code) => ({
  value: code,
  label: countryName(code),
}));

const displayLanguageNames = (() => {
  try {
    return new Intl.DisplayNames(["en"], { type: "language" });
  } catch {
    return null;
  }
})();

function intlLanguageName(code: string): string | null {
  try {
    const name = displayLanguageNames?.of(code);
    return name && name !== code ? name : null;
  } catch {
    return null;
  }
}

// Common ISO 639-1 codes; TMDB accepts the bare two-letter form.
const LANGUAGE_CODES =
  "en fr de es it pt nl sv da fi nb pl ru uk cs sk hu ro bg el tr ar he hi bn ta te ml th vi id ms zh ja ko fa ur sr hr sl et lv lt is ga cy ca eu gl af sw so".split(
    " ",
  );

const LANGUAGE_NAMES: Record<string, string> = Object.fromEntries(
  LANGUAGE_CODES.map((code) => [code, intlLanguageName(code) ?? code.toUpperCase()]),
);

/** English name for a language code, falling back to Intl then to the code. */
export function languageName(code: string): string {
  return LANGUAGE_NAMES[code] ?? intlLanguageName(code) ?? code.toUpperCase();
}

export const LANGUAGE_OPTIONS: DiscoverOption[] = LANGUAGE_CODES.map((code) => ({
  value: code,
  label: LANGUAGE_NAMES[code],
}));

// A short list of major locales for the Display Language row.
const DISPLAY_LANGUAGE_CODES = [
  "en-US",
  "en-GB",
  "de-DE",
  "fr-FR",
  "es-ES",
  "es-MX",
  "it-IT",
  "pt-BR",
  "pt-PT",
  "nl-NL",
  "pl-PL",
  "ru-RU",
  "sv-SE",
  "da-DK",
  "fi-FI",
  "nb-NO",
  "ja-JP",
  "ko-KR",
  "zh-CN",
  "zh-TW",
  "tr-TR",
  "hi-IN",
  "ar-SA",
];

function localeLabel(tag: string): string {
  const [language, region] = tag.split("-");
  const name = languageName(language);
  return region ? `${name} (${countryName(region)})` : name;
}

export const DISPLAY_LANGUAGES: DiscoverOption[] = DISPLAY_LANGUAGE_CODES.map((value) => ({
  value,
  label: localeLabel(value),
}));

/** Label for a display locale, including one that is not in the static list. */
export function displayLanguageLabel(tag: string): string {
  return DISPLAY_LANGUAGES.find((option) => option.value === tag)?.label ?? localeLabel(tag);
}
