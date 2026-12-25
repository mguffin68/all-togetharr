// Lucide icon set (https://lucide.dev), ISC licensed. Paths vendored from the
// Lucide repo so the app gains no npm dependency.

const ICON_PROPS = {
  width: 16,
  height: 16,
  viewBox: "0 0 24 24",
  fill: "none",
  stroke: "currentColor",
  strokeWidth: 1.5,
  strokeLinecap: "round",
  strokeLinejoin: "round",
  "aria-hidden": true,
} as const;

/** Lucide `image-plus`: Change poster. */
export function ImagePlusIcon() {
  return (
    <svg {...ICON_PROPS}>
      <path d="M16 5h6" />
      <path d="M19 2v6" />
      <path d="M21 11.5V19a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h7.5" />
      <path d="m21 15-3.086-3.086a2 2 0 0 0-2.828 0L6 21" />
      <circle cx="9" cy="9" r="2" />
    </svg>
  );
}

/** Lucide `wallpaper`: Change background. */
export function WallpaperIcon() {
  return (
    <svg {...ICON_PROPS}>
      <path d="M12 17v4" />
      <path d="M8 21h8" />
      <path d="m9 17 6.1-6.1a2 2 0 0 1 2.81.01L22 15" />
      <circle cx="8" cy="9" r="2" />
      <rect x="2" y="3" width="20" height="14" rx="2" />
    </svg>
  );
}

/** Lucide `trash`: Delete movie/series. */
export function TrashIcon() {
  return (
    <svg {...ICON_PROPS}>
      <path d="M10 11v6" />
      <path d="M14 11v6" />
      <path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6" />
      <path d="M3 6h18" />
      <path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2" />
    </svg>
  );
}

interface SizedIconProps {
  size?: number;
}

function sizedProps(size = 18) {
  return { ...ICON_PROPS, width: size, height: size };
}

/** Lucide `compass`: Discover navigation. */
export function CompassIcon({ size }: SizedIconProps) {
  return (
    <svg {...sizedProps(size)}>
      <circle cx="12" cy="12" r="10" />
      <polygon points="16.24 7.76 14.12 14.12 7.76 16.24 9.88 9.88 16.24 7.76" />
    </svg>
  );
}

/** Lucide `film`: Library navigation. */
export function FilmIcon({ size }: SizedIconProps) {
  return (
    <svg {...sizedProps(size)}>
      <rect width="18" height="18" x="3" y="3" rx="2" />
      <path d="M7 3v18" />
      <path d="M3 7.5h4" />
      <path d="M3 12h18" />
      <path d="M3 16.5h4" />
      <path d="M17 3v18" />
      <path d="M17 7.5h4" />
      <path d="M17 16.5h4" />
    </svg>
  );
}

/** Lucide `user`: Account menu trigger. */
export function UserIcon({ size }: SizedIconProps) {
  return (
    <svg {...sizedProps(size)}>
      <path d="M19 21v-2a4 4 0 0 0-4-4H9a4 4 0 0 0-4 4v2" />
      <circle cx="12" cy="7" r="4" />
    </svg>
  );
}

/** Lucide `external-link`: Open full desktop site. */
export function ExternalLinkIcon({ size }: SizedIconProps) {
  return (
    <svg {...sizedProps(size)}>
      <path d="M15 3h6v6" />
      <path d="M10 14 21 3" />
      <path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6" />
    </svg>
  );
}

/** Lucide `sun`: Light theme toggle. */
export function SunIcon({ size }: SizedIconProps) {
  return (
    <svg {...sizedProps(size)}>
      <circle cx="12" cy="12" r="4" />
      <path d="M12 2v2" />
      <path d="M12 20v2" />
      <path d="m4.93 4.93 1.41 1.41" />
      <path d="m17.66 17.66 1.41 1.41" />
      <path d="M2 12h2" />
      <path d="M20 12h2" />
      <path d="m6.34 17.66-1.41 1.41" />
      <path d="m19.07 4.93-1.41 1.41" />
    </svg>
  );
}

/** Lucide `moon`: Dark theme toggle. */
export function MoonIcon({ size }: SizedIconProps) {
  return (
    <svg {...sizedProps(size)}>
      <path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z" />
    </svg>
  );
}

/** Lucide `wifi-off`: Offline status. */
export function WifiOffIcon({ size }: SizedIconProps) {
  return (
    <svg {...sizedProps(size)}>
      <path d="M12 20h.01" />
      <path d="M8.5 16.429a5 5 0 0 1 7 0" />
      <path d="M5 12.859a10 10 0 0 1 5.17-2.69" />
      <path d="M19 12.859a10 10 0 0 0-2.007-1.523" />
      <path d="M2 8.82a15 15 0 0 1 4.177-2.643" />
      <path d="M22 8.82a15 15 0 0 0-11.288-3.764" />
      <path d="m2 2 20 20" />
    </svg>
  );
}

/** Lucide `triangle-alert`: Server unreachable status. */
export function AlertTriangleIcon({ size }: SizedIconProps) {
  return (
    <svg {...sizedProps(size)}>
      <path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3" />
      <path d="M12 9v4" />
      <path d="M12 17h.01" />
    </svg>
  );
}

/** Lucide `x`: Close menu dialog. */
export function CloseIcon({ size }: SizedIconProps) {
  return (
    <svg {...sizedProps(size)}>
      <path d="M18 6 6 18" />
      <path d="m6 6 12 12" />
    </svg>
  );
}

/** Lucide `search`: Search movies and series. */
export function SearchIcon({ size }: SizedIconProps) {
  return (
    <svg {...sizedProps(size)}>
      <circle cx="11" cy="11" r="8" />
      <path d="m21 21-4.3-4.3" />
    </svg>
  );
}

/** Lucide `star`: TMDB user rating. */
export function StarIcon({ size }: SizedIconProps) {
  return (
    <svg {...sizedProps(size)}>
      <path d="M11.525 2.295a.53.53 0 0 1 .95 0l2.31 4.679a2.123 2.123 0 0 0 1.595 1.16l5.166.756a.53.53 0 0 1 .294.904l-3.736 3.638a2.123 2.123 0 0 0-.611 1.878l.882 5.14a.53.53 0 0 1-.771.56l-4.618-2.428a2.122 2.122 0 0 0-1.973 0L6.396 21.01a.53.53 0 0 1-.77-.56l.881-5.139a2.122 2.122 0 0 0-.611-1.879L2.16 9.795a.53.53 0 0 1 .294-.906l5.165-.755a2.122 2.122 0 0 0 1.597-1.16z" />
    </svg>
  );
}

/** Lucide `check`: Health check passed. */
export function CheckIcon({ size }: SizedIconProps) {
  return (
    <svg {...sizedProps(size)}>
      <path d="M20 6 9 17l-5-5" />
    </svg>
  );
}

/** Lucide `minus`: Health check not applicable. */
export function MinusIcon({ size }: SizedIconProps) {
  return (
    <svg {...sizedProps(size)}>
      <path d="M5 12h14" />
    </svg>
  );
}
