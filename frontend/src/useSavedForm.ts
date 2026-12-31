import { useState } from "react";

/**
 * A form over values saved on the server. It shows the saved values until the user changes something
 * or presses Save. From then on the whole form is the user's, until a save works: values that load
 * again do not touch it, and Save sends what it shows.
 */
export function useSavedForm<T extends object>(saved: T) {
  const [draft, setDraft] = useState<T | null>(null);
  return {
    form: draft ?? saved,
    /** Also true when a value was typed and changed back. */
    changed: draft !== null,
    edit: (change: Partial<T>) => setDraft((d) => ({ ...(d ?? saved), ...change })),
    /** Call it first when Save is pressed, before any check. */
    keep: () => setDraft((d) => d ?? saved),
    /** After a save that worked. Only what was changed since it was sent stays the user's. */
    finish: (sent: T, answer: T) =>
      setDraft((d) => {
        const later = Object.entries(d ?? sent).filter(([key, value]) => value !== sent[key as keyof T]);
        return later.length > 0 ? { ...answer, ...Object.fromEntries(later) } : null;
      }),
  };
}
