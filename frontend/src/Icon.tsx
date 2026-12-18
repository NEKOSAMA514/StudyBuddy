/**
 * Lucide icons, Copyright (c) 2026 Lucide Icons and Contributors (ISC).
 * Source: https://github.com/lucide-icons/lucide/tree/main/icons
 * License: public/licenses/lucide.txt
 */
const icons = {
  // 工作台图标沿用「统一聚焦」原稿中的矢量路径。
  book: <path d="M12 6C9.8 4.1 5.2 3.7 2.3 4.8v14.3c3-1.2 7.5-.9 9.7 1 2.2-1.9 6.7-2.2 9.7-1V4.8C18.8 3.7 14.2 4.1 12 6Zm0 0v14" />,
  expand: <path d="M9 4H4v5M15 4h5v5M9 20H4v-5M15 20h5v-5" />,
  globe: <path d="M21 12a9 9 0 1 1-18 0a9 9 0 1 1 18 0 M3 12h18 M12 3C6 8 6 16 12 21C18 16 18 8 12 3" />,
  scan: <path d="M8 3H5a2 2 0 0 0-2 2v3m13-5h3a2 2 0 0 1 2 2v3M3 16v3a2 2 0 0 0 2 2h3m13-5v3a2 2 0 0 1-2 2h-3M6 12h12" />,
  voice: <path d="M8 6a4 4 0 0 1 8 0v6a4 4 0 0 1-8 0ZM5 11.5a7 7 0 0 0 14 0M12 18.5V22" />,
  user: <path d="M16 8a4 4 0 1 1-8 0a4 4 0 1 1 8 0M4 21a8 6 0 1 1 16 0" />,
  key: <path d="M14.5 3a6.5 6.5 0 1 1-2.4 12.55L9.5 18H7v2H3v-4.5L8.6 10A6.5 6.5 0 0 1 14.5 3ZM16 7h.1" />,
  desk: <path d="M4 4h6v7H4zM14 4h6v4h-6zM4 15h6v5H4zm10-3h6v8h-6z" />,
  folder: <path d="M2 6a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2Z" />,
  star: <path d="M12 2.8 14.9 8.6 21.3 9.6 16.7 14 17.8 20.6 12 17.5 6.2 20.6 7.3 14 2.7 9.6 9.1 8.6Z" />,
  gear: <path d="M12 9a3 3 0 1 0 0 6a3 3 0 1 0 0-6 M9 3.8 9.8 2h4.4l.8 1.8.6 1.1 2.4 1.4 2-.1 2 3.6-1.3 1.5v2.2l1.3 1.4-2.1 3.6-2-.2-2.4 1.4-.9 2.3h-5l-.9-2.3-2.4-1.4-2 .2-2-3.6 1.3-1.4v-2.2L2 9.8l2-3.6 2 .1 2.4-1.4Z" />,
  rail: <path d="M5 4h14q2 0 2 2v12q0 2-2 2H5q-2 0-2-2V6q0-2 2-2ZM9 4v16" />,
  search: <path d="M20.8 20.8 16 16 M18 10.5a7.5 7.5 0 1 1-15 0a7.5 7.5 0 1 1 15 0Z" />,
  spinner: <path d="M21 12a9 9 0 1 1-9-9" />,
  error: <><circle cx="12" cy="12" r="9" /><path d="M12 7v6m0 3v.25" /></>,
  pause: <path d="M8 5v14M16 5v14" />,
  close: <path d="m6 6 12 12 M18 6 6 18" />,
  sun: <path d="M17 12a5 5 0 1 1-10 0 5 5 0 0 1 10 0M12 1v3M12 20v3M1 12h3M20 12h3M4.2 4.2l2.1 2.1M17.7 17.7l2.1 2.1M19.8 4.2l-2.1 2.1M6.3 17.7l-2.1 2.1" />,
  moon: <path d="M21 15.4A9.5 9.5 0 0 1 8.6 3.1 9.3 9.3 0 1 0 21 15.4Z" />,
  down: <path d="m6 9 6 6 6-6" />,
  upload: <path d="m7 8 5-5 5 5M12 3v12M3 14.5v4a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-4" />,
  link: <path d="M9 14.7 14.7 9M11.6 6l2.1-2.1a4.5 4.5 0 0 1 6.4 6.4L18 12.4M6 11.6l-2.1 2.1a4.5 4.5 0 0 0 6.4 6.4l2.1-2.1" />,
  chev: <path d="m9 5 7 7-7 7" />,
  add: <path d="M12 5v14M5 12h14" />,
  back: <path d="m15 5-7 7 7 7" />,
  return: <path d="m8 4-5 5 5 5M3 9h11a5 5 0 0 1 0 10h-3" />,
  restart: <path d="M20.5 9a9 9 0 0 0-14.7-3.4L3.3 8.3M3.3 3v5.3h5.3M3.5 15a9 9 0 0 0 14.7 3.4l2.5-2.7m0 5.3v-5.3h-5.3" />,
  network: <path d="M4.5 9h5v6h-5zM15.5 2.5h5v5h-5zm0 14h5v5h-5zM9.5 12H12q1 0 1-1V6q0-1 1-1h1.5M13 11v7q0 1 1 1h1.5" />,
  pin: <path d="m15 3 6 6m-4.8-4.8-7 4-3.5-.3-1.2 1.3 10.3 10.3 1.3-1.2-.3-3.5 4-7M3 21l6.4-6.4" />,
  film: <path d="M4 4.5h16a1.7 1.7 0 0 1 1.7 1.7v11.6a1.7 1.7 0 0 1-1.7 1.7H4a1.7 1.7 0 0 1-1.7-1.7V6.2A1.7 1.7 0 0 1 4 4.5ZM10 8.6 15.6 12 10 15.4Z" />,
  file: <path d="M6 2.5h8L20 8v11.8a1.8 1.8 0 0 1-1.8 1.8H6a1.8 1.8 0 0 1-1.8-1.8V4.3A1.8 1.8 0 0 1 6 2.5ZM13.8 3v5.5H19 M8.5 12.5h7M8.5 16.5h5" />,
  "notebook-pen": (
    <>
      <path d="M13.4 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-7.4" />
      <path d="M2 6h4" />
      <path d="M2 10h4" />
      <path d="M2 14h4" />
      <path d="M2 18h4" />
      <path d="M21.378 5.626a1 1 0 1 0-3.004-3.004l-5.01 5.012a2 2 0 0 0-.506.854l-.837 2.87a.5.5 0 0 0 .62.62l2.87-.837a2 2 0 0 0 .854-.506z" />
    </>
  ),
  "panels-top-left": (
    <>
      <rect width="18" height="18" x="3" y="3" rx="2" />
      <path d="M3 9h18" />
      <path d="M9 21V9" />
    </>
  ),
  video: (
    <>
      <path d="m16 13 5.223 3.482a.5.5 0 0 0 .777-.416V7.87a.5.5 0 0 0-.752-.432L16 10.5" />
      <rect x="2" y="6" width="14" height="12" rx="2" />
    </>
  ),
  "file-text": (
    <>
      <path d="M6 22a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h8a2.4 2.4 0 0 1 1.704.706l3.588 3.588A2.4 2.4 0 0 1 20 8v12a2 2 0 0 1-2 2z" />
      <path d="M14 2v5a1 1 0 0 0 1 1h5" />
      <path d="M10 9H8" />
      <path d="M16 13H8" />
      <path d="M16 17H8" />
    </>
  ),
};

export function Icon({
  name,
  className,
}: {
  name: keyof typeof icons;
  className?: string;
}) {
  return (
    <svg
      className={className}
      data-icon={name}
      width="20"
      height="20"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.6"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      {icons[name]}
    </svg>
  );
}
