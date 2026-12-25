const LANGUAGE_MAP: Record<string, string> = {
  eng: "English",
  fre: "French",
  fra: "French",
  ger: "German",
  deu: "German",
  spa: "Spanish",
  ita: "Italian",
  jpn: "Japanese",
  kor: "Korean",
  chi: "Chinese",
  zho: "Chinese",
  por: "Portuguese",
  rus: "Russian",
  dut: "Dutch",
  nld: "Dutch",
  swe: "Swedish",
  nor: "Norwegian",
  dan: "Danish",
  fin: "Finnish",
  pol: "Polish",
};

const CODEC_LABELS: Record<string, string> = {
  hevc: "HEVC",
  h264: "H.264",
  av1: "AV1",
  mpeg4: "MPEG-4",
  vp9: "VP9",
};

const HDR_LABELS: Record<string, string> = {
  "HDR10": "HDR10",
  HLG: "HLG",
  DV: "Dolby Vision",
};

const CHANNEL_LABELS: Record<number, string> = {
  1: "1.0",
  2: "2.0",
  6: "5.1",
  8: "7.1",
};

const AUDIO_CODEC_LABELS: Record<string, string> = {
  eac3: "EAC3",
  truehd: "TrueHD",
  dts: "DTS",
  aac: "AAC",
  ac3: "AC3",
  flac: "FLAC",
  opus: "Opus",
};

export function formatCodecLabel(codec: string | null): string {
  if (!codec) return "";
  return CODEC_LABELS[codec.toLowerCase()] ?? codec.toUpperCase();
}

export function formatHdrLabel(hdr: string | null): string {
  if (!hdr) return "";
  return HDR_LABELS[hdr] ?? hdr;
}

export function formatChannelLabel(channels: number | null): string {
  if (channels === null) return "";
  if (channels in CHANNEL_LABELS) return CHANNEL_LABELS[channels];
  return `${channels}ch`;
}

export function formatLanguageName(code: string | null): string {
  if (!code) return "";
  return LANGUAGE_MAP[code.toLowerCase()] ?? code.toUpperCase();
}

export function formatAudioCodec(codec: string): string {
  return AUDIO_CODEC_LABELS[codec.toLowerCase()] ?? codec.toUpperCase();
}

export function formatVideoSummary(
  videoCodec: string | null,
  resolution: string | null,
  hdr: string | null,
): string {
  const parts: string[] = [];
  const codecLabel = formatCodecLabel(videoCodec);
  if (codecLabel) parts.push(codecLabel);
  if (resolution) parts.push(resolution);
  const hdrLabel = formatHdrLabel(hdr);
  if (hdrLabel) parts.push(hdrLabel);
  return parts.join(" \u00b7 ");
}

export function formatAudioTrack(
  codec: string | null,
  channels: number | null,
  language: string | null,
): string {
  const parts: string[] = [];
  const langName = formatLanguageName(language);
  if (langName) parts.push(langName);
  if (codec) {
    const codecLabel = formatAudioCodec(codec);
    if (codecLabel) parts.push(codecLabel);
  }
  const chLabel = formatChannelLabel(channels);
  if (chLabel) parts.push(chLabel);
  return parts.join(" ");
}

export function formatSubtitleList(languages: string[] | null): string {
  if (!languages || languages.length === 0) return "";
  return languages.map(formatLanguageName).filter(Boolean).join(", ");
}

export type MediaInfo = {
  videoCodec: string | null;
  resolution: string | null;
  hdr: string | null;
  audio: { codec: string | null; channels: number | null; language: string | null }[] | null;
  subtitleLanguages: string[] | null;
};

export function hasMediaInfo(media: MediaInfo): boolean {
  const videoCodec = media.videoCodec !== null && media.videoCodec !== "";
  const resolution = media.resolution !== null && media.resolution !== "";
  const hdr = media.hdr !== null && media.hdr !== "";
  const audio = media.audio !== null && media.audio.length > 0;
  const subtitles = media.subtitleLanguages !== null && media.subtitleLanguages.length > 0;
  return videoCodec || resolution || hdr || audio || subtitles;
}
