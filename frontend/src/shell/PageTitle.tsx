import { createContext, useContext, useEffect, useState, type ReactNode } from "react";

interface PageTitleContextValue {
  override: string | undefined;
  setOverride: (name: string | undefined) => void;
}

const PageTitleContext = createContext<PageTitleContextValue | null>(null);

export function PageTitleProvider({ children }: { children: ReactNode }) {
  const [override, setOverride] = useState<string | undefined>(undefined);
  return (
    <PageTitleContext.Provider value={{ override, setOverride }}>
      {children}
    </PageTitleContext.Provider>
  );
}

export function usePageTitleOverride(): string | undefined {
  return useContext(PageTitleContext)?.override;
}

export function usePageTitle(name: string | undefined) {
  const ctx = useContext(PageTitleContext);
  useEffect(() => {
    if (!ctx) return;
    ctx.setOverride(name);
    return () => ctx.setOverride(undefined);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [name]);
}
