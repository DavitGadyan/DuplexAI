import type { SVGProps } from "react";

/**
 * Inline icon set, filled and compact like the template's. Decorative by
 * default (aria-hidden); the control that contains an icon carries the label.
 */

type IconProps = SVGProps<SVGSVGElement> & { size?: number };

function Svg({ size = 18, children, ...props }: IconProps) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="currentColor" aria-hidden="true" focusable="false" {...props}>
      {children}
    </svg>
  );
}

const stroke = { fill: "none", stroke: "currentColor", strokeWidth: 2, strokeLinecap: "round", strokeLinejoin: "round" } as const;

export const Icon = {
  dashboard: (p: IconProps) => (<Svg {...p}><path d="M4 5a2 2 0 0 1 2-2h4v8H4V5Zm10-2h4a2 2 0 0 1 2 2v3h-6V3ZM4 13h6v8H6a2 2 0 0 1-2-2v-6Zm10-3h6v9a2 2 0 0 1-2 2h-4V10Z" /></Svg>),
  chat: (p: IconProps) => (<Svg {...p}><path d="M4 4h12a2 2 0 0 1 2 2v7a2 2 0 0 1-2 2H9l-4 3.5V15H4a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2Zm16 5h.5A1.5 1.5 0 0 1 22 10.5v6a1.5 1.5 0 0 1-1.5 1.5H20v2.5L17 18h-5.5a1.5 1.5 0 0 1-1.4-1H16a4 4 0 0 0 4-4V9Z" /></Svg>),
  reports: (p: IconProps) => (<Svg {...p}><path d="M6 2h8l5 5v13a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2Zm7 1.5V8h4.5L13 3.5ZM8 12v1.5h8V12H8Zm0 3.5V17h8v-1.5H8Zm0-7V10h3V8.5H8Z" /></Svg>),
  ear: (p: IconProps) => (<Svg {...p}><path d="M12 2a7 7 0 0 0-7 7 1 1 0 1 0 2 0 5 5 0 0 1 10 0c0 1.7-.8 2.6-1.9 3.7C14 13.900 13 15 13 17a2 2 0 0 1-3.800.9 1 1 0 1 0-1.800.8A4 4 0 0 0 15 17c0-1.200.6-1.900 1.500-2.900C17.700 12.900 19 11.500 19 9a7 7 0 0 0-7-7Zm0 4a3 3 0 0 0-3 3 1 1 0 1 0 2 0 1 1 0 0 1 2 0c0 .5-.2.8-.7 1.300-.6.6-1.300 1.400-1.300 2.700a1 1 0 1 0 2 0c0-.5.2-.8.7-1.300.6-.6 1.300-1.400 1.300-2.700a3 3 0 0 0-3-3Z" /></Svg>),
  sessions: (p: IconProps) => (<Svg {...p}><path d="M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20Zm1 5v4.600l3.200 1.900-1 1.700L11 12.700V7h2Z" /></Svg>),
  tasks: (p: IconProps) => (<Svg {...p}><path d="M4 4h16a1 1 0 0 1 1 1v3a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1Zm0 6.500h10a1 1 0 0 1 1 1v3a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1v-3a1 1 0 0 1 1-1ZM4 17h6a1 1 0 0 1 1 1v2a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1v-2a1 1 0 0 1 1-1Z" /></Svg>),
  agent: (p: IconProps) => (<Svg {...p}><path d="M12 2a1.500 1.500 0 0 1 1 2.600V6h3a3 3 0 0 1 3 3v6a3 3 0 0 1-3 3H8a3 3 0 0 1-3-3V9a3 3 0 0 1 3-3h3V4.600A1.500 1.500 0 0 1 12 2ZM9 10.500a1.500 1.500 0 1 0 0 3 1.500 1.500 0 0 0 0-3Zm6 0a1.500 1.500 0 1 0 0 3 1.500 1.500 0 0 0 0-3ZM2 11h2v4H2v-4Zm18 0h2v4h-2v-4ZM8 20h8v2H8v-2Z" /></Svg>),
  cpu: (p: IconProps) => (<Svg {...p}><path d="M9 2h2v3h2V2h2v3h1a3 3 0 0 1 3 3v1h3v2h-3v2h3v2h-3v1a3 3 0 0 1-3 3h-1v3h-2v-3h-2v3H9v-3H8a3 3 0 0 1-3-3v-1H2v-2h3v-2H2V9h3V8a3 3 0 0 1 3-3h1V2Zm0 7v6h6V9H9Z" /></Svg>),
  tools: (p: IconProps) => (<Svg {...p}><path d="M14.700 2.300a5 5 0 0 0-4.600 6.900l-7.500 7.500a2 2 0 1 0 2.800 2.800l7.500-7.500a5 5 0 0 0 6.600-6.200l-3 3-2.400-.600-.600-2.400 3-3a5 5 0 0 0-1.800-.500Z" /></Svg>),
  flask: (p: IconProps) => (<Svg {...p}><path d="M9 2h6v2h-1v5.200l5.300 8.500A2.200 2.200 0 0 1 17.400 21H6.600a2.200 2.200 0 0 1-1.900-3.300L10 9.200V4H9V2Zm.900 12-2.500 4h9.200l-2.500-4H9.900Z" /></Svg>),
  sun: (p: IconProps) => (<Svg {...p}><circle cx="12" cy="12" r="4.2" /><path {...stroke} d="M12 2.5v2.2M12 19.3v2.2M2.5 12h2.2M19.3 12h2.2M5.3 5.3l1.55 1.55M17.15 17.15l1.55 1.55M5.3 18.7l1.55-1.55M17.15 6.85l1.55-1.55" /></Svg>),
  moon: (p: IconProps) => (<Svg {...p}><path d="M20.5 14.2A8.5 8.5 0 0 1 9.8 3.5a.7.7 0 0 0-.9-.85A9.8 9.8 0 1 0 21.35 15.1a.7.7 0 0 0-.85-.9Z" /></Svg>),
  bell: (p: IconProps) => (<Svg {...p}><path d="M12 2a6 6 0 0 0-6 6v3.600l-1.700 3A1 1 0 0 0 5.200 16h13.600a1 1 0 0 0 .9-1.500L18 11.600V8a6 6 0 0 0-6-6Zm-2.500 16a2.500 2.500 0 0 0 5 0h-5Z" /></Svg>),
  user: (p: IconProps) => (<Svg {...p}><path d="M12 3a4.500 4.500 0 1 1 0 9 4.500 4.500 0 0 1 0-9Zm0 11c4.400 0 8 2.200 8 5v2H4v-2c0-2.800 3.600-5 8-5Z" /></Svg>),
  mic: (p: IconProps) => (<Svg {...p}><path d="M12 2a3.500 3.500 0 0 1 3.500 3.500v6a3.500 3.500 0 1 1-7 0v-6A3.500 3.500 0 0 1 12 2ZM6 11a1 1 0 1 0-2 0 8 8 0 0 0 7 7.900V21H8v2h8v-2h-3v-2.100A8 8 0 0 0 20 11a1 1 0 1 0-2 0 6 6 0 0 1-12 0Z" /></Svg>),
  micOff: (p: IconProps) => (<Svg {...p}><path d="M3.700 2.300 2.300 3.700l6.200 6.200v1.600a3.500 3.500 0 0 0 5.200 3l1.500 1.500A6 6 0 0 1 6 11a1 1 0 1 0-2 0 8 8 0 0 0 7 7.900V21H8v2h8v-2h-3v-2.100a8 8 0 0 0 3.600-1.400l3.700 3.700 1.400-1.400L3.700 2.300ZM15.500 5.500v5.800l-6.800-6.800a3.500 3.500 0 0 1 6.800 1ZM20 11a8 8 0 0 1-.6 3l-1.600-1.600c.1-.4.200-.900.200-1.400a1 1 0 1 1 2 0Z" /></Svg>),
  send: (p: IconProps) => (<Svg {...p}><path d="M3.400 3.300a1 1 0 0 1 1.100-.200l16 8a1 1 0 0 1 0 1.800l-16 8a1 1 0 0 1-1.400-1.200L5.300 13H12a1 1 0 1 0 0-2H5.300L3.100 4.300a1 1 0 0 1 .3-1Z" /></Svg>),
  stop: (p: IconProps) => (<Svg {...p}><rect x="5" y="5" width="14" height="14" rx="3" /></Svg>),
  close: (p: IconProps) => (<Svg {...p}><path {...stroke} d="M6 6l12 12M18 6 6 18" /></Svg>),
  check: (p: IconProps) => (<Svg {...p}><path {...stroke} d="m5 12.500 4.500 4.500L19 7.500" /></Svg>),
  chevronLeft: (p: IconProps) => (<Svg {...p}><path {...stroke} d="m14.500 6-6 6 6 6" /></Svg>),
  chevronRight: (p: IconProps) => (<Svg {...p}><path {...stroke} d="m9.500 6 6 6-6 6" /></Svg>),
  arrowUpRight: (p: IconProps) => (<Svg {...p}><path {...stroke} d="M7 17 17 7M9 7h8v8" /></Svg>),
  search: (p: IconProps) => (<Svg {...p}><path {...stroke} d="M11 4a7 7 0 1 1 0 14 7 7 0 0 1 0-14Zm9 16-3.800-3.800" /></Svg>),
  eye: (p: IconProps) => (<Svg {...p}><path d="M12 5c5 0 8.700 3.500 10 7-1.300 3.500-5 7-10 7S3.300 15.500 2 12c1.300-3.500 5-7 10-7Zm0 3.500a3.500 3.500 0 1 0 0 7 3.500 3.500 0 0 0 0-7Z" /></Svg>),
  shield: (p: IconProps) => (<Svg {...p}><path d="M12 2 4 5v6c0 5 3.400 9.300 8 11 4.600-1.700 8-6 8-11V5l-8-3Zm-1.200 13.400-3.200-3.200 1.400-1.400 1.800 1.800 4.400-4.400 1.400 1.400-5.800 5.800Z" /></Svg>),
  alert: (p: IconProps) => (<Svg {...p}><path d="M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20Zm-1 5h2v7h-2V7Zm1 8.500a1.300 1.300 0 1 1 0 2.600 1.300 1.300 0 0 1 0-2.600Z" /></Svg>),
  wave: (p: IconProps) => (<Svg {...p}><path {...stroke} d="M3 12h2m3-5v10m4-13v16m4-12v8m3-5h2" /></Svg>),
  brain: (p: IconProps) => (<Svg {...p}><path d="M9 3a3 3 0 0 0-3 3 3 3 0 0 0-2 5.200A3.500 3.500 0 0 0 6 17a3 3 0 0 0 5 2.200V4a3 3 0 0 0-2-1Zm6 0a3 3 0 0 0-2 1v15.200A3 3 0 0 0 18 17a3.500 3.500 0 0 0 2-5.800A3 3 0 0 0 18 6a3 3 0 0 0-3-3Z" /></Svg>),
  calendar: (p: IconProps) => (<Svg {...p}><path d="M7 2h2v2h6V2h2v2h1a3 3 0 0 1 3 3v11a3 3 0 0 1-3 3H6a3 3 0 0 1-3-3V7a3 3 0 0 1 3-3h1V2ZM5 10v8a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-8H5Z" /></Svg>),
  link: (p: IconProps) => (<Svg {...p}><path {...stroke} d="M10 14a4 4 0 0 0 5.700 0l3-3a4 4 0 0 0-5.700-5.700l-1 1M14 10a4 4 0 0 0-5.700 0l-3 3a4 4 0 0 0 5.700 5.700l1-1" /></Svg>),
  play: (p: IconProps) => (<Svg {...p}><path d="M7 4.500v15a1 1 0 0 0 1.500.900l12-7.500a1 1 0 0 0 0-1.700l-12-7.500A1 1 0 0 0 7 4.500Z" /></Svg>),
  refresh: (p: IconProps) => (<Svg {...p}><path {...stroke} d="M20 11a8 8 0 0 0-14.500-4M4 5v4h4m-4 4a8 8 0 0 0 14.500 4M20 19v-4h-4" /></Svg>),
  clock: (p: IconProps) => (<Svg {...p}><circle {...stroke} cx="12" cy="12" r="9" /><path {...stroke} d="M12 7v5l3 2" /></Svg>),
  bolt: (p: IconProps) => (<Svg {...p}><path d="M13 2 4 14h6l-1 8 9-12h-6l1-8Z" /></Svg>),
  gauge: (p: IconProps) => (<Svg {...p}><path {...stroke} d="M4 17a8 8 0 1 1 16 0M12 17l4-6" /><circle cx="12" cy="17" r="1.6" /></Svg>),
  lock: (p: IconProps) => (<Svg {...p}><path d="M7 10V7a5 5 0 0 1 10 0v3h1a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2h1Zm2 0h6V7a3 3 0 0 0-6 0v3Z" /></Svg>),
  database: (p: IconProps) => (<Svg {...p}><ellipse {...stroke} cx="12" cy="5.5" rx="7.5" ry="3" /><path {...stroke} d="M4.5 5.5v13c0 1.7 3.400 3 7.500 3s7.500-1.300 7.500-3v-13M4.5 12c0 1.700 3.400 3 7.500 3s7.500-1.300 7.500-3" /></Svg>),
  layers: (p: IconProps) => (<Svg {...p}><path {...stroke} d="m12 3 9 5-9 5-9-5 9-5Zm-9 9 9 5 9-5M3 16l9 5 9-5" /></Svg>),
  globeOff: (p: IconProps) => (<Svg {...p}><circle {...stroke} cx="12" cy="12" r="9" /><path {...stroke} d="M3 12h18M12 3c2.500 2.500 3.500 5.500 3.500 9s-1 6.500-3.500 9c-2.500-2.500-3.500-5.500-3.500-9S9.500 5.500 12 3ZM4 4l16 16" /></Svg>),
  checkCircle: (p: IconProps) => (<Svg {...p}><path d="M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20Zm-1.200 14.400-4.200-4.200 1.400-1.400 2.800 2.800 5.600-5.600 1.400 1.400-7 7Z" /></Svg>),
  xCircle: (p: IconProps) => (<Svg {...p}><path d="M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20Zm3.500 5.100 1.400 1.400L13.400 12l3.500 3.500-1.400 1.400-3.500-3.500-3.500 3.500-1.400-1.400 3.500-3.500-3.500-3.500 1.400-1.400 3.500 3.500 3.500-3.500Z" /></Svg>),
  quote: (p: IconProps) => (<Svg {...p}><path d="M4 11a5 5 0 0 1 5-5v2a3 3 0 0 0-3 3h3v7H4v-7Zm10 0a5 5 0 0 1 5-5v2a3 3 0 0 0-3 3h3v7h-5v-7Z" /></Svg>),
  route: (p: IconProps) => (<Svg {...p}><circle cx="6" cy="18" r="2.500" /><circle cx="18" cy="6" r="2.500" /><path {...stroke} d="M8.500 18H15a3 3 0 0 0 0-6H9a3 3 0 0 1 0-6h6.500" /></Svg>),
  memory: (p: IconProps) => (<Svg {...p}><path d="M3 7h18v10H3V7Zm3 2v6h2V9H6Zm4 0v6h2V9h-2Zm4 0v6h2V9h-2ZM5 18h2v2H5v-2Zm4 0h2v2H9v-2Zm4 0h2v2h-2v-2Zm4 0h2v2h-2v-2Z" /></Svg>),
};

export function Logo({ size = 28 }: { size?: number }) {
  // Two overlapping speech arcs: one conversation, two agents.
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" fill="none" aria-hidden="true">
      <rect width="32" height="32" rx="9" fill="var(--color-surface-2)" stroke="var(--color-stroke-strong)" />
      <path d="M9 21V11a2 2 0 0 1 2-2h4.500a7 7 0 0 1 0 14H11a2 2 0 0 1-2-2Z" fill="var(--color-accent)" />
      <path d="M17 9h1.500a7 7 0 0 1 0 14H17a9 9 0 0 0 0-14Z" fill="var(--color-accent2)" />
    </svg>
  );
}
