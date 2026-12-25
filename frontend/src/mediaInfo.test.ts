import { describe, expect, it } from "vitest";
import {
  formatCodecLabel,
  formatHdrLabel,
  formatChannelLabel,
  formatLanguageName,
  formatAudioCodec,
  formatVideoSummary,
  formatAudioTrack,
  formatSubtitleList,
  hasMediaInfo,
  type MediaInfo,
} from "./titles/mediaInfo";

describe("formatCodecLabel", () => {
  it("maps known codecs", () => {
    expect(formatCodecLabel("hevc")).toBe("HEVC");
    expect(formatCodecLabel("h264")).toBe("H.264");
    expect(formatCodecLabel("av1")).toBe("AV1");
    expect(formatCodecLabel("mpeg4")).toBe("MPEG-4");
    expect(formatCodecLabel("vp9")).toBe("VP9");
  });

  it("uppercases unknown codecs", () => {
    expect(formatCodecLabel("xyz")).toBe("XYZ");
  });

  it("is case-insensitive", () => {
    expect(formatCodecLabel("H264")).toBe("H.264");
    expect(formatCodecLabel("HEVC")).toBe("HEVC");
    expect(formatCodecLabel("Av1")).toBe("AV1");
  });

  it("returns empty string for null", () => {
    expect(formatCodecLabel(null)).toBe("");
  });
});

describe("formatHdrLabel", () => {
  it("maps HDR formats", () => {
    expect(formatHdrLabel("HDR10")).toBe("HDR10");
    expect(formatHdrLabel("HLG")).toBe("HLG");
    expect(formatHdrLabel("DV")).toBe("Dolby Vision");
  });

  it("returns empty string for null", () => {
    expect(formatHdrLabel(null)).toBe("");
  });
});

describe("formatChannelLabel", () => {
  it("maps standard channel counts", () => {
    expect(formatChannelLabel(1)).toBe("1.0");
    expect(formatChannelLabel(2)).toBe("2.0");
    expect(formatChannelLabel(6)).toBe("5.1");
    expect(formatChannelLabel(8)).toBe("7.1");
  });

  it("uses Nch for other counts", () => {
    expect(formatChannelLabel(3)).toBe("3ch");
    expect(formatChannelLabel(4)).toBe("4ch");
    expect(formatChannelLabel(10)).toBe("10ch");
  });

  it("returns empty string for null", () => {
    expect(formatChannelLabel(null)).toBe("");
  });
});

describe("formatLanguageName", () => {
  it("maps common ISO 639-2 codes", () => {
    expect(formatLanguageName("eng")).toBe("English");
    expect(formatLanguageName("fre")).toBe("French");
    expect(formatLanguageName("fra")).toBe("French");
    expect(formatLanguageName("ger")).toBe("German");
    expect(formatLanguageName("deu")).toBe("German");
    expect(formatLanguageName("spa")).toBe("Spanish");
    expect(formatLanguageName("ita")).toBe("Italian");
    expect(formatLanguageName("jpn")).toBe("Japanese");
    expect(formatLanguageName("kor")).toBe("Korean");
    expect(formatLanguageName("chi")).toBe("Chinese");
    expect(formatLanguageName("zho")).toBe("Chinese");
    expect(formatLanguageName("por")).toBe("Portuguese");
    expect(formatLanguageName("rus")).toBe("Russian");
    expect(formatLanguageName("dut")).toBe("Dutch");
    expect(formatLanguageName("nld")).toBe("Dutch");
    expect(formatLanguageName("swe")).toBe("Swedish");
    expect(formatLanguageName("nor")).toBe("Norwegian");
    expect(formatLanguageName("dan")).toBe("Danish");
    expect(formatLanguageName("fin")).toBe("Finnish");
    expect(formatLanguageName("pol")).toBe("Polish");
  });

  it("uppercases unknown codes", () => {
    expect(formatLanguageName("tlh")).toBe("TLH");
    expect(formatLanguageName("xyz")).toBe("XYZ");
  });

  it("is case-insensitive", () => {
    expect(formatLanguageName("ENG")).toBe("English");
    expect(formatLanguageName("Fre")).toBe("French");
    expect(formatLanguageName("JPN")).toBe("Japanese");
  });

  it("returns empty string for null", () => {
    expect(formatLanguageName(null)).toBe("");
  });
});

describe("formatAudioCodec", () => {
  it("maps known audio codecs", () => {
    expect(formatAudioCodec("eac3")).toBe("EAC3");
    expect(formatAudioCodec("truehd")).toBe("TrueHD");
    expect(formatAudioCodec("dts")).toBe("DTS");
    expect(formatAudioCodec("aac")).toBe("AAC");
    expect(formatAudioCodec("ac3")).toBe("AC3");
    expect(formatAudioCodec("flac")).toBe("FLAC");
    expect(formatAudioCodec("opus")).toBe("Opus");
  });

  it("uppercases unknown codecs", () => {
    expect(formatAudioCodec("xyz")).toBe("XYZ");
  });

  it("is case-insensitive", () => {
    expect(formatAudioCodec("EAC3")).toBe("EAC3");
    expect(formatAudioCodec("Aac")).toBe("AAC");
    expect(formatAudioCodec("TRUEHD")).toBe("TrueHD");
  });
});

describe("formatVideoSummary", () => {
  it("shows codec, resolution, and HDR when all present", () => {
    expect(formatVideoSummary("hevc", "2160p", "HDR10")).toBe("HEVC · 2160p · HDR10");
  });

  it("shows Dolby Vision for DV", () => {
    expect(formatVideoSummary("av1", "2160p", "DV")).toBe("AV1 · 2160p · Dolby Vision");
  });

  it("omits missing parts", () => {
    expect(formatVideoSummary("hevc", null, null)).toBe("HEVC");
    expect(formatVideoSummary(null, "1080p", null)).toBe("1080p");
    expect(formatVideoSummary(null, null, "HLG")).toBe("HLG");
    expect(formatVideoSummary("h264", "1080p", null)).toBe("H.264 · 1080p");
  });

  it("returns empty string when all null", () => {
    expect(formatVideoSummary(null, null, null)).toBe("");
  });
});

describe("formatAudioTrack", () => {
  it("shows language, codec, and channels", () => {
    expect(formatAudioTrack("eac3", 6, "eng")).toBe("English EAC3 5.1");
  });

  it("omits null language", () => {
    expect(formatAudioTrack("aac", 2, null)).toBe("AAC 2.0");
  });

  it("omits null channels", () => {
    expect(formatAudioTrack("aac", null, "eng")).toBe("English AAC");
  });

  it("omits both null language and channels", () => {
    expect(formatAudioTrack("aac", null, null)).toBe("AAC");
  });

  it("omits null codec", () => {
    expect(formatAudioTrack(null, 2, "eng")).toBe("English 2.0");
  });

  it("uppercases codec", () => {
    expect(formatAudioTrack("truehd", 8, "eng")).toBe("English TrueHD 7.1");
  });
});

describe("formatSubtitleList", () => {
  it("shows language names joined with comma", () => {
    expect(formatSubtitleList(["eng", "fre"])).toBe("English, French");
  });

  it("returns empty string for null or empty", () => {
    expect(formatSubtitleList(null)).toBe("");
    expect(formatSubtitleList([])).toBe("");
  });

  it("filters out unknown codes? No, shows uppercased", () => {
    expect(formatSubtitleList(["tlh"])).toBe("TLH");
  });
});

describe("hasMediaInfo", () => {
  function make(info: Partial<MediaInfo>): MediaInfo {
    return {
      videoCodec: null,
      resolution: null,
      hdr: null,
      audio: null,
      subtitleLanguages: null,
      ...info,
    };
  }

  it("returns false when all fields are null", () => {
    expect(hasMediaInfo(make({}))).toBe(false);
  });

  it("returns true when videoCodec is set", () => {
    expect(hasMediaInfo(make({ videoCodec: "hevc" }))).toBe(true);
  });

  it("returns true when resolution is set", () => {
    expect(hasMediaInfo(make({ resolution: "1080p" }))).toBe(true);
  });

  it("returns true when hdr is set", () => {
    expect(hasMediaInfo(make({ hdr: "HDR10" }))).toBe(true);
  });

  it("returns true when audio array is non-empty", () => {
    expect(hasMediaInfo(make({ audio: [{ codec: "aac", channels: 2, language: "eng" }] }))).toBe(true);
  });

  it("returns false when audio is empty array", () => {
    expect(hasMediaInfo(make({ audio: [] }))).toBe(false);
  });

  it("returns true when subtitleLanguages is non-empty", () => {
    expect(hasMediaInfo(make({ subtitleLanguages: ["eng"] }))).toBe(true);
  });

  it("returns false when subtitleLanguages is empty array", () => {
    expect(hasMediaInfo(make({ subtitleLanguages: [] }))).toBe(false);
  });
});
