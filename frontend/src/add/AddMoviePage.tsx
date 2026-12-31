import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate, Link } from "react-router";
import { fetchApi, ApiError } from "../api";
import { usePageUser } from "../session";
import { AVAILABILITY_OPTIONS, type MinimumAvailability } from "../titles/availability";
import { type Monitor, MONITOR_OPTIONS } from "./monitor";
import { useRootFolders, useQualityProfiles } from "../sharedQueries";
import TmdbKeyNeeded, { isTmdbKeyMissing } from "../components/TmdbKeyNeeded";

type SeriesType = "standard" | "daily";

const SERIES_TYPE_OPTIONS: { value: SeriesType; label: string }[] = [
  { value: "standard", label: "Standard" },
  { value: "daily", label: "Daily" },
];

interface SearchMovieResult {
  tmdb_id: number;
  name: string;
  year?: number | null;
  overview: string | null;
  poster_path: string | null;
  in_library: boolean;
}

interface RequestResponse {
  request: { status: string; name: string };
  already_available: boolean;
}

type PickerValues = Record<
  number,
  {
    profileId: number;
    folderId: number;
    minimumAvailability: MinimumAvailability;
    monitor: Monitor;
    seriesType: SeriesType;
  }
>;

export default function AddMoviePage({ role, titleType = "movie" }: { role?: string | null; titleType?: "movie" | "series" }) {
  const isSeries = titleType === "series";
  const qc = useQueryClient();
  const navigate = useNavigate();
  const [submitted, setSubmitted] = useState<string>("");
  const [formQuery, setFormQuery] = useState("");
  const [openPicker, setOpenPicker] = useState<number | null>(null);
  const [pickerValues, setPickerValues] = useState<PickerValues>({});
  const isRequester = role === "requester";
  const pageUser = usePageUser();
  const [requestMessages, setRequestMessages] = useState<Record<number, string>>({});
  const [requestErrors, setRequestErrors] = useState<Record<number, string>>({});
  const [pendingRequestId, setPendingRequestId] = useState<number | null>(null);

  const profilesQuery = useQualityProfiles({ enabled: !isRequester });
  const foldersQuery = useRootFolders({ enabled: !isRequester });

  const defaultProfileId =
    profilesQuery.data?.find((p) => p.is_default)?.id ??
    profilesQuery.data?.[0]?.id;
  const defaultFolderId =
    foldersQuery.data?.find((f) => f.accessible)?.id ??
    foldersQuery.data?.[0]?.id;

  const searchQuery = useQuery<SearchMovieResult[]>({
    queryKey: ["search-metadata", { submitted }],
    queryFn: async () => {
      const qs = new URLSearchParams();
      qs.set("query", submitted);
      qs.set("type", titleType);
      return fetchApi(`/api/v1/search/metadata?${qs.toString()}`) as Promise<
        SearchMovieResult[]
      >;
    },
    enabled: !!submitted,
  });

  const addMutation = useMutation({
    mutationFn: (body: {
      tmdb_id: number;
      type: string;
      quality_profile_id: number;
      root_folder_id: number;
      minimum_availability?: MinimumAvailability;
      monitor?: Monitor;
      series_type?: SeriesType;
    }) => fetchApi("/api/v1/titles", { method: "POST", body: JSON.stringify(body) }),
    onSuccess: (data: unknown) => {
      if (data && typeof data === "object" && "id" in data) {
        qc.invalidateQueries({ queryKey: ["titles"] });
        navigate(`/titles/${(data as { id: number }).id}`);
      }
    },
  });

  const requestMutation = useMutation<RequestResponse, Error, { tmdb_id: number; type: "movie" | "series"; pageUser: number | null }>({
    mutationFn: ({ pageUser, ...body }) =>
      fetchApi("/api/v1/requests", { method: "POST", body: JSON.stringify(body) }, pageUser) as Promise<RequestResponse>,
    onMutate: (vars) => {
      setPendingRequestId(vars.tmdb_id);
      setRequestErrors((prev) => ({ ...prev, [vars.tmdb_id]: "" }));
    },
    onSuccess: (data, vars) => {
      const available = data.already_available || data.request.status === "available";
      setRequestMessages((prev) => ({
        ...prev,
        [vars.tmdb_id]: available ? "Already available to watch." : "Requested. You'll get it when it's ready.",
      }));
    },
    onError: (err, vars) => {
      setRequestErrors((prev) => ({
        ...prev,
        [vars.tmdb_id]: err instanceof ApiError ? err.message : "Request failed.",
      }));
    },
    onSettled: (_data, _err, vars) => {
      setPendingRequestId((id) => (id === vars.tmdb_id ? null : id));
    },
  });

  const handleSearch = (e: React.FormEvent) => {
    e.preventDefault();
    const q = formQuery.trim();
    if (!q) return;
    setSubmitted(q);
  };

  // Role gate
  if (!isRequester && role !== "admin" && role !== "manager") {
    return (
      <div>
        <h2 className="text-xl font-semibold mt-4">{isSeries ? "Add a series" : "Add a movie"}</h2>
        <p className="mt-2">{isSeries ? "Adding series needs a manager or admin." : "Adding movies needs a manager or admin."}</p>
      </div>
    );
  }

  // Missing config check (only when BOTH queries have resolved)
  const hasProfiles = !!profilesQuery.data?.length;
  const hasFolders = !!foldersQuery.data?.length;
  const configResolved = profilesQuery.isSuccess && foldersQuery.isSuccess;
  if (!isRequester && configResolved && (!hasProfiles || !hasFolders)) {
    return (
      <div>
        <h2 className="text-xl font-semibold mt-4">{isSeries ? "Add a series" : "Add a movie"}</h2>
        <p className="mt-2 panel-off">
          Add a root folder in Settings first.{" "}
          <Link to="/settings/media">Go to Settings</Link>
        </p>
      </div>
    );
  }

  const results = searchQuery.data ?? [];

  const ensurePickerDefaults = (tmdbId: number) => {
    if (!(tmdbId in pickerValues)) {
      setPickerValues((prev) => ({
        ...prev,
        [tmdbId]: {
          profileId: defaultProfileId!,
          folderId: defaultFolderId!,
          minimumAvailability: "released",
          monitor: "all",
          seriesType: "standard",
        },
      }));
    }
  };

  const openPickerFor = (tmdbId: number) => {
    ensurePickerDefaults(tmdbId);
    addMutation.reset();
    setOpenPicker(tmdbId);
  };

  return (
    <div>
      <h2 className="text-xl font-semibold">
        {isRequester ? (isSeries ? "Request a series" : "Request a movie") : isSeries ? "Add a series" : "Add a movie"}
      </h2>
      <form onSubmit={handleSearch} className="mt-4">
        <label htmlFor="search-movie" className="block text-sm font-medium">
          {isSeries ? "Search series" : "Search movies"}
        </label>
        <input
          id="search-movie"
          className="settings-field mt-1"
          placeholder={isSeries ? "Search TMDB for series..." : "Search TMDB for movies..."}
          value={formQuery}
          onChange={(e) => setFormQuery(e.target.value)}
        />
        <button type="submit" className="btn mt-2">
          Search
        </button>
      </form>

      {/* Skeleton */}
      {searchQuery.isFetching && !searchQuery.data && (
        <ul className="mt-4 space-y-2">
          {Array.from({ length: 4 }).map((_, i) => (
            <li key={`skeleton-${i}`} className="flex gap-3 p-3 rounded border border-gray-200 dark:border-gray-700">
              <span className="h-24 w-16 flex-shrink-0 skeleton" />
              <span className="flex-1 space-y-2">
                <span className="block h-4 w-2/3 skeleton" />
                <span className="block h-3 w-1/2 skeleton" />
              </span>
            </li>
          ))}
        </ul>
      )}

      {/* Search error */}
      {searchQuery.isError &&
        (isTmdbKeyMissing(searchQuery.error) ? (
          <div className="mt-4">
            <TmdbKeyNeeded role={role} />
          </div>
        ) : (
          <p className="mt-4 panel-error">
            {searchQuery.error instanceof ApiError
              ? searchQuery.error.message
              : "Search failed."}{" "}
            <button
              className="retry-btn"
              onClick={() => searchQuery.refetch()}
            >
              Retry
            </button>
          </p>
        ))}

      {/* Results */}
      {searchQuery.isSuccess && (
        <ul>
          {results.length === 0 && (
            <li>{isSeries ? "No series found." : "No movies found."}</li>
          )}
          {results.map((r) => (
            <li key={r.tmdb_id} aria-label={r.name} className="flex gap-3 p-3 rounded border border-gray-200 dark:border-gray-700 mb-2">
              {/* Poster */}
              {r.poster_path ? (
                <img
                  src={`https://image.tmdb.org/t/p/w185${r.poster_path}`}
                  alt=""
                  className="w-16 h-24 object-cover flex-shrink-0"
                />
              ) : (
                <div className="w-16 h-24 flex-shrink-0 rounded bg-[#183B5C]" />
              )}

              {/* Info */}
              <div className="flex-1 min-w-0">
                <div className="font-medium">
                  {r.name}
                  {r.year ? ` (${r.year})` : null}
                  {r.in_library && (
                    <span className="ml-2 px-1 py-0.5 rounded text-xs bg-green-600 text-white">
                      In library
                    </span>
                  )}
                </div>
                <p className="text-sm text-gray-500 dark:text-gray-400 line-clamp-2 mt-1">
                  {r.overview}
                </p>

                {/* Inline picker */}
                {openPicker === r.tmdb_id && (
                  <div className="mt-2 space-y-2">
                    <label
                      htmlFor={`profile-${r.tmdb_id}`}
                      className="block text-sm font-medium"
                    >
                      Quality profile
                    </label>
                    <select
                      id={`profile-${r.tmdb_id}`}
                      className="settings-field"
                      value={pickerValues[r.tmdb_id]?.profileId ?? defaultProfileId}
                      onChange={(e) => {
                        const key = r.tmdb_id;
                        setPickerValues((prev) => ({
                          ...prev,
                          [key]: {
                            ...prev[key],
                            profileId: Number(e.target.value),
                          },
                        }));
                      }}
                    >
                      {profilesQuery.data!.map((p) => (
                        <option key={p.id} value={p.id}>
                          {p.name}
                        </option>
                      ))}
                    </select>

                    <label
                      htmlFor={`folder-${r.tmdb_id}`}
                      className="block text-sm font-medium"
                    >
                      Root folder
                    </label>
                    <select
                      id={`folder-${r.tmdb_id}`}
                      className="settings-field"
                      value={pickerValues[r.tmdb_id]?.folderId ?? defaultFolderId}
                      onChange={(e) => {
                        const key = r.tmdb_id;
                        setPickerValues((prev) => ({
                          ...prev,
                          [key]: {
                            ...prev[key],
                            folderId: Number(e.target.value),
                          },
                        }));
                      }}
                    >
                      {foldersQuery.data!.map((f) => (
                        <option key={f.id} value={f.id}>
                          {f.path}
                        </option>
                      ))}
                    </select>

                    {isSeries ? (
                      <>
                        <label
                          htmlFor={`monitor-${r.tmdb_id}`}
                          className="block text-sm font-medium"
                        >
                          Monitor
                        </label>
                        <select
                          id={`monitor-${r.tmdb_id}`}
                          className="settings-field"
                          value={pickerValues[r.tmdb_id]?.monitor ?? "all"}
                          onChange={(e) => {
                            const key = r.tmdb_id;
                            setPickerValues((prev) => ({
                              ...prev,
                              [key]: {
                                ...prev[key],
                                monitor: e.target.value as Monitor,
                              },
                            }));
                          }}
                        >
                          {MONITOR_OPTIONS.map((opt) => (
                            <option key={opt.value} value={opt.value}>
                              {opt.label}
                            </option>
                          ))}
                        </select>

                        <label
                          htmlFor={`series-type-${r.tmdb_id}`}
                          className="block text-sm font-medium"
                        >
                          Series type
                        </label>
                        <select
                          id={`series-type-${r.tmdb_id}`}
                          className="settings-field"
                          value={pickerValues[r.tmdb_id]?.seriesType ?? "standard"}
                          onChange={(e) => {
                            const key = r.tmdb_id;
                            setPickerValues((prev) => ({
                              ...prev,
                              [key]: {
                                ...prev[key],
                                seriesType: e.target.value as SeriesType,
                              },
                            }));
                          }}
                        >
                          {SERIES_TYPE_OPTIONS.map((opt) => (
                            <option key={opt.value} value={opt.value}>
                              {opt.label}
                            </option>
                          ))}
                        </select>
                      </>
                    ) : (
                      <>
                        <label
                          htmlFor={`availability-${r.tmdb_id}`}
                          className="block text-sm font-medium"
                        >
                          Minimum availability
                        </label>
                        <select
                          id={`availability-${r.tmdb_id}`}
                          className="settings-field"
                          value={pickerValues[r.tmdb_id]?.minimumAvailability ?? "released"}
                          onChange={(e) => {
                            const key = r.tmdb_id;
                            setPickerValues((prev) => ({
                              ...prev,
                              [key]: {
                                ...prev[key],
                                minimumAvailability: e.target.value as MinimumAvailability,
                              },
                            }));
                          }}
                        >
                          {AVAILABILITY_OPTIONS.map((opt) => (
                            <option key={opt.value} value={opt.value}>
                              {opt.label}
                            </option>
                          ))}
                        </select>
                      </>
                    )}

                    {addMutation.status === "error" && (
                      <p className="panel-error text-sm">
                        {addMutation.error instanceof ApiError
                          ? addMutation.error.message
                          : ""}
                      </p>
                    )}

                    <div className="flex gap-2">
                      <button
                        type="button"
                        className="btn"
                        onClick={() => {
                          const key = r.tmdb_id;
                          const vals = pickerValues[key] || {
                            profileId: defaultProfileId,
                            folderId: defaultFolderId,
                            minimumAvailability: "released",
                            monitor: "all" as Monitor,
                            seriesType: "standard" as SeriesType,
                          };
                          if (isSeries) {
                            addMutation.mutate({
                              tmdb_id: r.tmdb_id,
                              type: "series",
                              quality_profile_id: vals.profileId,
                              root_folder_id: vals.folderId,
                              monitor: vals.monitor,
                              series_type: vals.seriesType,
                            });
                          } else {
                            addMutation.mutate({
                              tmdb_id: r.tmdb_id,
                              type: "movie",
                              quality_profile_id: vals.profileId,
                              root_folder_id: vals.folderId,
                              minimum_availability: vals.minimumAvailability,
                            });
                          }
                        }}
                        disabled={addMutation.isPending}
                      >
                        {isSeries ? "Add series" : "Add movie"}
                      </button>
                      <button
                        type="button"
                        className="btn btn--ghost"
                        onClick={() => setOpenPicker(null)}
                      >
                        Cancel
                      </button>
                    </div>
                  </div>
                )}

                {/* Add button */}
                {!isRequester && !r.in_library && openPicker !== r.tmdb_id && (
                  <button
                    type="button"
                    className="btn mt-2"
                    onClick={() => openPickerFor(r.tmdb_id)}
                    disabled={addMutation.isPending}
                  >
                    Add
                  </button>
                )}

                {/* Request button (requesters) */}
                {isRequester &&
                  (requestMessages[r.tmdb_id] ? (
                    <p className="mute mt-2">{requestMessages[r.tmdb_id]}</p>
                  ) : (
                    <>
                      <button
                        type="button"
                        className="btn mt-2"
                        onClick={() => requestMutation.mutate({ tmdb_id: r.tmdb_id, type: titleType, pageUser })}
                        disabled={pendingRequestId === r.tmdb_id}
                      >
                        {pendingRequestId === r.tmdb_id ? "Requesting…" : "Request"}
                      </button>
                      {requestErrors[r.tmdb_id] && (
                        <p className="panel-error mt-2">{requestErrors[r.tmdb_id]}</p>
                      )}
                    </>
                  ))}
              </div>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
