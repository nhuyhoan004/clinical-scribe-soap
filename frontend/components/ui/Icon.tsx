/* components/ui/Icon.tsx — bộ icon vẽ tay bằng SVG inline.
 * ============================================================================
 *
 * Không nạp font icon từ CDN: bớt một phụ thuộc mạng và tránh cảnh nhấp nháy ô
 * vuông trước khi font tải xong. Mỗi mục là danh sách lệnh `d` của <path>; giữ
 * chung một khung 24×24 để mọi icon cùng trọng lượng nét khi thu nhỏ.
 */

export const ICON_PATHS: Record<string, string[]> = {
  dashboard: ["M4 4h6v6H4zM14 4h6v4h-6zM14 12h6v8h-6zM4 14h6v6H4z"],
  encounters: [
    "M8 3v4M16 3v4M4 9h16",
    "M5 5h14a1 1 0 0 1 1 1v13a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1z",
  ],
  queue: ["M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z", "M14 2v6h6M9 15l2 2 4-4"],
  transcript: ["M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z", "M8 9h8M8 13h5"],
  note: ["M12 20h9", "M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z"],
  icd: ["M4 6h16M4 12h16M4 18h10", "M18 15v6M15 18h6"],
  history: ["M3 12a9 9 0 1 0 3-6.7L3 8", "M3 3v5h5M12 7v5l4 2"],
  copilot: [
    "M12 3v3M12 18v3M3 12h3M18 12h3",
    "M7.5 7.5 5.5 5.5M16.5 16.5l2 2M16.5 7.5l2-2M7.5 16.5l-2 2",
    "M12 8.5A3.5 3.5 0 1 0 12 15.5 3.5 3.5 0 0 0 12 8.5z",
  ],
  audit: ["M9 11l3 3L22 4", "M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11"],
  settings: [
    "M12 15.5A3.5 3.5 0 1 0 12 8.5a3.5 3.5 0 0 0 0 7z",
    "M19.4 15a1.6 1.6 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.6 1.6 0 0 0-1.8-.3 1.6 1.6 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.6 1.6 0 0 0-1-1.500 1.6 1.6 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.6 1.6 0 0 0 .3-1.8 1.6 1.6 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.6 1.6 0 0 0 1.5-1 1.6 1.6 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.6 1.6 0 0 0 1.8.3H9a1.6 1.6 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.6 1.6 0 0 0 1 1.5 1.6 1.6 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.6 1.6 0 0 0-.3 1.8V9a1.6 1.6 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.6 1.6 0 0 0-1.5 1z",
  ],
  profile: ["M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2", "M12 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8z"],
  sign: ["M3 17c3-6 6 3 9-3s6 2 9-4", "M3 21h18"],
  bell: ["M18 8a6 6 0 1 0-12 0c0 7-3 9-3 9h18s-3-2-3-9M13.7 21a2 2 0 0 1-3.4 0"],
  search: ["M20 20l-3.5-3.5", "M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14z"],
  filter: ["M3 5h18M7 12h10M11 19h2"],
  plus: ["M12 5v14M5 12h14"],
  check: ["M20 6 9 17l-5-5"],
  x: ["M18 6 6 18M6 6l12 12"],
  alert: ["M12 9v4M12 17h.01", "M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"],
  info: ["M12 16v-4M12 8h.01", "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z"],
  inbox: ["M22 12h-6l-2 3h-4l-2-3H2", "M5.4 5.1 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.4-6.9A2 2 0 0 0 16.8 4H7.2a2 2 0 0 0-1.8 1.1z"],
  clock: ["M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z", "M12 7v5l3 2"],
  logout: ["M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4", "M16 17l5-5-5-5M21 12H9"],
  refresh: ["M3 12a9 9 0 0 1 15.5-6.4L21 8", "M21 3v5h-5M21 12a9 9 0 0 1-15.5 6.4L3 16M3 21v-5h5"],
  dots: ["M12 6.5h.01M12 12h.01M12 17.5h.01"],
  back: ["M19 12H5m7-7-7 7 7 7"],
  fwd: ["M5 12h14m-7-7 7 7-7 7"],
  mic: ["M12 15a4 4 0 0 0 4-4V6a4 4 0 0 0-8 0v5a4 4 0 0 0 4 4z", "M5 11a7 7 0 0 0 14 0M12 18v3M8 21h8"],
  stop: ["M8 8h8v8H8z", "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z"],
  play: ["M8 5v14l11-7z"],
  user: ["M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2", "M12 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8z"],
  users: [
    "M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2",
    "M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8z",
    "M23 21v-2a4 4 0 0 0-3-3.87",
    "M16 3.13a4 4 0 0 1 0 7.75",
  ],
  shield: ["M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z", "M9 12l2 2 4-4"],
  chart: ["M3 3v18h18", "M7 15l3-4 3 3 4-6"],
  stethoscope: [
    "M6 3v6a5 5 0 0 0 10 0V3",
    "M4 3h3M15 3h3M11 14v2a5 5 0 0 0 10 0v-2",
    "M21 12a1.5 1.5 0 1 0 0-3 1.5 1.5 0 0 0 0 3z",
  ],
  trash: [
    "M3 6h18",
    "M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6",
    "M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2",
    "M10 11v6M14 11v6",
  ],
  copy: [
    "M9 9h11v11H9z",
    "M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1",
  ],
  download: ["M12 3v12", "M7 10l5 5 5-5", "M5 21h14"],
  spinner: [
    "M21 12a9 9 0 1 1-6.219-8.56",
  ],
  checkCircle: [
    "M22 11.08V12a10 10 0 1 1-5.93-9.14",
    "M22 4L12 14.01l-3-3",
  ],
};

export type IconName = keyof typeof ICON_PATHS | string;

/** Icon SVG. `size` tính bằng px; tên không có trong bộ thì rơi về "info". */
export function Icon({ name, size = 17, className }: { name: IconName; size?: number; className?: string }) {
  if (name === "dots" || name === "more") {
    return (
      <svg
        width={size}
        height={size}
        viewBox="0 0 24 24"
        fill="currentColor"
        aria-hidden="true"
        className={className}
      >
        <circle cx="12" cy="5" r="1.8" />
        <circle cx="12" cy="12" r="1.8" />
        <circle cx="12" cy="19" r="1.8" />
      </svg>
    );
  }

  if (name === "dotsHorizontal") {
    return (
      <svg
        width={size}
        height={size}
        viewBox="0 0 24 24"
        fill="currentColor"
        aria-hidden="true"
        className={className}
      >
        <circle cx="5" cy="12" r="1.8" />
        <circle cx="12" cy="12" r="1.8" />
        <circle cx="19" cy="12" r="1.8" />
      </svg>
    );
  }

  const paths = ICON_PATHS[name] || ICON_PATHS.info;
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      className={className}
    >
      {paths.map((d, index) => (
        <path key={index} d={d} />
      ))}
    </svg>
  );
}
