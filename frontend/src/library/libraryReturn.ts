/**
 * The Library view a title was opened from, or the whole Library. The page
 * state only ever supplies the filters, never the page to go to.
 */
export function libraryReturn(state: unknown) {
  const search = (state as { librarySearch?: unknown } | null)?.librarySearch;
  return {
    pathname: "/library",
    search: typeof search === "string" ? new URLSearchParams(search).toString() : "",
  };
}
