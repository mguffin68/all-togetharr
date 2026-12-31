import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { afterEach, describe, expect, it } from "vitest";

import { THEMES } from "./theme";

// The label of a switched-off primary button can be read in every theme, on the desktop (#158) and the phone (#160).
// jsdom knows neither hover nor color-mix, so this works out the few rules for buttons itself.

const css = readFileSync(join(dirname(__filename), "index.css"), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
const rules = [...css.matchAll(/(?:^|\n)([^\s@{}][^{}]*)\{([^{}]*)\}/g)].flatMap(([, selectors, body]) =>
  selectors.split(",").map((selector) => ({
    selector: selector.trim(),
    set: Object.fromEntries(body.split(";").filter((x) => x.includes(":")).map((x) => [x.slice(0, x.indexOf(":")).trim(), x.slice(x.indexOf(":") + 1).trim()])),
  })),
);
const weight = (selector: string) => (selector.match(/[.[:](?!:)/g) ?? []).length;

/** What the style sheet says for an element, while the pointer is on it or presses it. */
function styleOf(el: Element, states: string[] = []): Record<string, string> {
  const matching = rules.filter(({ selector }) => {
    const plain = states.reduce((s, state) => s.split(state).join(""), selector);
    return !/:(hover|active|focus)|::/.test(plain) && el.matches(plain);
  });
  matching.sort((a, b) => weight(a.selector) - weight(b.selector));
  return Object.assign({}, ...matching.map((rule) => rule.set));
}

type Colour = [number, number, number, number];
function colour(value: string, vars: Record<string, string>): Colour {
  const ref = /^var\((--[\w-]+)\)$/.exec(value);
  if (ref) return colour(vars[ref[1]], vars);
  const faded = /^color-mix\(in oklab, (.+) (\d+)%, transparent\)$/.exec(value);
  if (faded) return [...colour(faded[1], vars).slice(0, 3), Number(faded[2]) / 100] as Colour;
  if (!/^#[\da-f]{6}$/i.test(value)) throw new Error(`Unknown colour: ${value}`);
  return [...[1, 3, 5].map((i) => parseInt(value.slice(i, i + 2), 16)), 1] as Colour;
}
const over = (top: Colour, below: Colour) => below.map((c, i) => (i === 3 ? 1 : c + (top[i] - c) * top[3])) as Colour;
function light(c: Colour): number {
  const [r, g, b] = c.map((x) => (x / 255 <= 0.04045 ? x / 255 / 12.92 : ((x / 255 + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}
function contrast(a: Colour, b: Colour): number {
  const [low, high] = [light(a), light(b)].sort((x, y) => x - y);
  return (high + 0.05) / (low + 0.05);
}

/** The label and the button as painted on a panel. */
function painted(classes: string, disabled: boolean, states: string[] = []) {
  const button = document.body.appendChild(document.createElement("button"));
  button.className = classes;
  button.disabled = disabled;
  const vars = styleOf(document.documentElement);
  const style = styleOf(button, states);
  const panel = colour("var(--surface)", vars);
  const fade = (c: Colour) => over([c[0], c[1], c[2], c[3] * Number(style.opacity ?? 1)], panel);
  const back = over(colour(style.background, vars), panel);
  return { back: fade(back), label: fade(over(colour(style.color, vars), back)), cursor: style.cursor };
}

afterEach(() => {
  document.body.innerHTML = "";
  delete document.documentElement.dataset.theme;
  delete document.documentElement.dataset.palette;
});

describe.each(THEMES)("$label", ({ id, mode }) => {
  const use = () => Object.assign(document.documentElement.dataset, { theme: mode, palette: id });

  describe.each([
    ["btn", ["btn"]],
    ["phone-btn", ["phone-btn", "phone-btn phone-btn--ghost", "phone-btn phone-btn--banner"]],
  ])("%s", (button, others) => {
    it.each([[[]], [[":hover"]], [[":hover", ":active"]]])("switched off, with %j: readable, and clearly off", (states) => {
      use();
      const off = painted(`${button} ${button}--primary`, true, states);
      expect(contrast(off.label, off.back)).toBeGreaterThanOrEqual(4.5);
      expect(off.cursor).toBe("not-allowed");
      expect(off.back).not.toEqual(painted(`${button} ${button}--primary`, false).back);
      for (const other of others) expect(off.back).not.toEqual(painted(other, false).back);
      expect(off.back).toEqual(painted(`${button} ${button}--primary`, true).back);
    });
  });
});
