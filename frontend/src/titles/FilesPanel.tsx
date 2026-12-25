import { Fragment, useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { fetchApi, ApiError } from "../api";
import { formatSize } from "../format";
import RemoveDownloadDialog from "../components/RemoveDownloadDialog";
import DeleteFileDialog from "../components/DeleteFileDialog";
import { useTitleDownloads } from "./downloads";
import {
  formatVideoSummary,
  formatAudioTrack,
  formatSubtitleList,
  hasMediaInfo,
  type MediaInfo,
} from "./mediaInfo";

interface AudioTrack {
  codec: string | null;
  channels: number | null;
  language: string | null;
}

interface FileEntry {
  id: number;
  path: string;
  size: number;
  quality: string | null;
  video_codec: string | null;
  resolution: string | null;
  hdr: string | null;
  audio: AudioTrack[] | null;
  subtitle_languages: string[] | null;
  download_id?: number | null;
}

interface FilesResponse {
  items: FileEntry[];
}

export default function FilesPanel({ titleId, role = null, embedded = false }: { titleId: string; role?: string | null; embedded?: boolean }) {
  // Removing a download is an admin-only action (DELETE /downloads/{id}
  // is admin-only on the backend), so only admins get the column and the
  // downloads lookup that powers it.
  const isAdmin = role === "admin";
  const query = useQuery<FilesResponse>({
    queryKey: ["title-files", titleId],
    queryFn: () =>
      fetchApi(`/api/v1/titles/${titleId}/files`) as Promise<FilesResponse>,
  });
  const queryClient = useQueryClient();
  const [removeTarget, setRemoveTarget] = useState<{
    id: number;
    releaseName: string;
    state: string;
  } | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<FileEntry | null>(null);
  const downloadsQuery = useTitleDownloads(titleId, isAdmin);
  const downloadsById = useMemo(
    () => new Map((downloadsQuery.data?.items ?? []).map((d) => [d.id, d])),
    [downloadsQuery.data],
  );

  const content = (
    <div className={isAdmin ? "table-scroll table-scroll--actions" : "table-scroll"}>
      {query.isError ? (
        <p className="panel-error">
          {query.error instanceof ApiError
            ? query.error.message
            : "Couldn't load files."}{" "}
          <button className="retry-btn" onClick={() => query.refetch()}>
            Retry
          </button>
        </p>
      ) : query.isPending ? (
        <p className="panel-off">Looking for files…</p>
      ) : !query.data?.items.length ? (
        <p className="panel-off">No file yet.</p>
      ) : (
        <table>
          <thead>
            <tr>
              {/* .panel table is table-layout: fixed, so every column needs a
                  declared width or it collapses to 0px and its content draws
                  outside the panel. Both sums are exactly 100%: 4 columns with
                  the admin Actions column, 3 without it. */}
              <th style={{ width: isAdmin ? "50%" : "72%" }}>Path</th>
              <th style={{ width: "15%" }}>Quality</th>
              <th style={{ width: "13%" }}>Size</th>
              {isAdmin && <th className="files-col-actions" style={{ width: "22%" }} />}
            </tr>
          </thead>
          <tbody>
            {query.data.items.map((file) => {
              const media: MediaInfo = {
                videoCodec: file.video_codec,
                resolution: file.resolution,
                hdr: file.hdr,
                audio: file.audio,
                subtitleLanguages: file.subtitle_languages,
              };

              const videoSummary = formatVideoSummary(
                media.videoCodec,
                media.resolution,
                media.hdr,
              );

              return (
                <Fragment key={file.id}>
                  <tr>
                    <td className="t" title={file.path}>
                      {file.path}
                    </td>
                    <td>{file.quality ?? "Unknown quality"}</td>
                    <td>{formatSize(file.size)}</td>
                    {isAdmin && (
                      <td>
                        <button
                          type="button"
                          className="btn btn--danger btn--sm"
                          aria-label={`Delete file ${file.path}`}
                          onClick={() => setDeleteTarget(file)}
                        >
                          Delete
                        </button>
                        {file.download_id != null && downloadsById.get(file.download_id) && (
                          <button
                            type="button"
                            className="btn btn--ghost btn--sm"
                            aria-label={`Remove file ${file.path}`}
                            onClick={() => {
                              const download = downloadsById.get(file.download_id!)!;
                              setRemoveTarget({
                                id: download.id,
                                releaseName: download.episode_label
                                  ? `${download.release_name} (${download.episode_label})`
                                  : download.release_name,
                                state: download.state,
                              });
                            }}
                          >
                            Remove
                          </button>
                        )}
                      </td>
                    )}
                  </tr>
                  {hasMediaInfo(media) && (
                    <tr>
                      <td colSpan={isAdmin ? 4 : 3} className="media-info-row">
                        {videoSummary && (
                          <div>
                            <span className="media-label">Video</span>{" "}
                            <span>{videoSummary}</span>
                          </div>
                        )}
                        {media.audio && media.audio.length > 0 && (
                          <div>
                            <span className="media-label">Audio</span>{" "}
                            <span>{media.audio.map((track) => formatAudioTrack(track.codec, track.channels, track.language)).join(" · ")}</span>
                          </div>
                        )}
                        {media.subtitleLanguages && media.subtitleLanguages.length > 0 && (
                          <div>
                            <span className="media-label">Subtitles</span>{" "}
                            <span>{formatSubtitleList(media.subtitleLanguages)}</span>
                          </div>
                        )}
                      </td>
                    </tr>
                  )}
                </Fragment>
              );
            })}
          </tbody>
        </table>
      )}
      {deleteTarget && (
        <DeleteFileDialog
          titleId={titleId}
          fileId={deleteTarget.id}
          filePath={deleteTarget.path}
          fileSize={deleteTarget.size}
          onClose={() => setDeleteTarget(null)}
          onInvalidated={() => {
            queryClient.invalidateQueries({ queryKey: ["title", titleId] });
            queryClient.invalidateQueries({ queryKey: ["title-files", titleId] });
            queryClient.invalidateQueries({ queryKey: ["title-downloads", titleId] });
            queryClient.invalidateQueries({ queryKey: ["title-history", titleId] });
          }}
        />
      )}
      {removeTarget && (
        <RemoveDownloadDialog
          releaseName={removeTarget.releaseName}
          downloadId={removeTarget.id}
          downloadState={removeTarget.state}
          onClose={() => setRemoveTarget(null)}
          onInvalidated={() => {
            queryClient.invalidateQueries({ queryKey: ["title", titleId] });
            queryClient.invalidateQueries({ queryKey: ["title-files", titleId] });
            queryClient.invalidateQueries({ queryKey: ["title-downloads", titleId] });
          }}
        />
      )}
    </div>
  );

  if (embedded) return content;

  return (
    <section className="panel mt-6" aria-labelledby="files-panel-title">
      <h2 id="files-panel-title">File</h2>
      {content}
    </section>
  );
}
