import React from "react";

export const THEME_STORAGE_KEY = "all-togetharr.theme";

export type ThemeMode = "light" | "dark";

export interface Theme {
  id: string;
  label: string;
  mode: ThemeMode;
}

export const THEMES: Theme[] = [
  { id: "station", label: "Station", mode: "light" },
  { id: "station-night", label: "Station Night", mode: "dark" },
  { id: "heritage", label: "Heritage Line", mode: "light" },
  { id: "last-train", label: "Last Train", mode: "dark" },
];

const THEME_COLORS: Record<string, string> = {
  station: "#12306b",
  "station-night": "#0e1e42",
  heritage: "#2a2622",
  "last-train": "#1c1030",
};

const DEFAULT_LIGHT = THEMES[0];
const DEFAULT_DARK = THEMES[1];

function safeGetItem(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

function safeSetItem(key: string, value: string): void {
  try {
    localStorage.setItem(key, value);
  } catch {
    // storage blocked
  }
}

function getSystemPreferredTheme(): Theme {
  if (
    typeof window !== "undefined" &&
    window.matchMedia("(prefers-color-scheme: dark)").matches
  ) {
    return DEFAULT_DARK;
  }
  return DEFAULT_LIGHT;
}

function themeById(id: string): Theme | undefined {
  return THEMES.find((t) => t.id === id);
}

function getInitialTheme(): Theme {
  const saved = safeGetItem(THEME_STORAGE_KEY);
  if (saved === "light") {
    return DEFAULT_LIGHT;
  }
  if (saved === "dark") {
    return DEFAULT_DARK;
  }
  const found = themeById(saved ?? "");
  if (found) {
    return found;
  }
  return getSystemPreferredTheme();
}

interface ThemeContextValue {
  theme: Theme;
  setTheme: (theme: Theme) => void;
}

const ThemeContext = React.createContext<ThemeContextValue | null>(null);

export function ThemeProvider({ children }: { children: React.ReactNode }) {
  const [theme, setThemeState] = React.useState<Theme>(getInitialTheme);

  const setTheme = React.useCallback((next: Theme) => {
    safeSetItem(THEME_STORAGE_KEY, next.id);
    setThemeState(next);
  }, []);

  React.useLayoutEffect(() => {
    document.documentElement.dataset.theme = theme.mode;
    document.documentElement.dataset.palette = theme.id;

    const themeColor = THEME_COLORS[theme.id] ?? THEME_COLORS.station;
    const metas = document.querySelectorAll<HTMLMetaElement>('meta[name="theme-color"]');
    let primary: HTMLMetaElement;
    if (metas.length > 0) {
      primary = metas[0];
      for (let i = 1; i < metas.length; i += 1) {
        metas[i].remove();
      }
      primary.removeAttribute("media");
    } else {
      primary = document.createElement("meta");
      primary.setAttribute("name", "theme-color");
      document.head.appendChild(primary);
    }
    primary.setAttribute("content", themeColor);
  }, [theme]);

  return (
    <ThemeContext.Provider value={{ theme, setTheme }}>
      {children}
    </ThemeContext.Provider>
  );
}

export function useTheme(): ThemeContextValue {
  const ctx = React.useContext(ThemeContext);
  if (!ctx) {
    throw new Error("useTheme must be used within a ThemeProvider");
  }
  return ctx;
}
