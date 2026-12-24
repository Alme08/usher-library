import type { JSX } from "react";

interface IconProps {
  readonly className?: string;
}

const ICON_PROPS = {
  width: 15,
  height: 15,
  viewBox: "0 0 24 24",
  fill: "none",
  stroke: "currentColor",
  strokeWidth: 1.6,
  strokeLinecap: "round" as const,
  strokeLinejoin: "round" as const,
  "aria-hidden": true as const,
};

export function ArrowLeftIcon({ className }: IconProps): JSX.Element {
  return (
    <svg {...ICON_PROPS} className={className}>
      <path d="M19 12H5" />
      <path d="m12 19-7-7 7-7" />
    </svg>
  );
}

export function ArrowRightIcon({ className }: IconProps): JSX.Element {
  return (
    <svg {...ICON_PROPS} className={className}>
      <path d="M5 12h14" />
      <path d="m12 5 7 7-7 7" />
    </svg>
  );
}

export function ChevronLeftIcon({ className }: IconProps): JSX.Element {
  return (
    <svg {...ICON_PROPS} className={className}>
      <path d="m15 18-6-6 6-6" />
    </svg>
  );
}

export function ChevronRightIcon({ className }: IconProps): JSX.Element {
  return (
    <svg {...ICON_PROPS} className={className}>
      <path d="m9 18 6-6-6-6" />
    </svg>
  );
}

export function ChevronDownIcon({ className }: IconProps): JSX.Element {
  return (
    <svg {...ICON_PROPS} className={className}>
      <path d="m6 9 6 6 6-6" />
    </svg>
  );
}

export function BookOpenIcon({ className }: IconProps): JSX.Element {
  return (
    <svg {...ICON_PROPS} className={className}>
      <path d="M2 4h7a4 4 0 0 1 3 1.4A4 4 0 0 1 15 4h7v15h-7a3 3 0 0 0-3 2 3 3 0 0 0-3-2H2z" />
      <path d="M12 5.4V21" />
    </svg>
  );
}

export function ScrollTextIcon({ className }: IconProps): JSX.Element {
  return (
    <svg {...ICON_PROPS} className={className}>
      <path d="M8 6h10" />
      <path d="M8 12h10" />
      <path d="M8 18h7" />
      <path d="M4 6h.01" />
      <path d="M4 12h.01" />
      <path d="M4 18h.01" />
    </svg>
  );
}

export function EyeIcon({ className }: IconProps): JSX.Element {
  return (
    <svg {...ICON_PROPS} className={className}>
      <path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12Z" />
      <circle cx="12" cy="12" r="3" />
    </svg>
  );
}

export function EyeOffIcon({ className }: IconProps): JSX.Element {
  return (
    <svg {...ICON_PROPS} className={className}>
      <path d="M9.88 9.88a3 3 0 1 0 4.24 4.24" />
      <path d="M10.73 5.08A10.4 10.4 0 0 1 12 5c6.5 0 10 7 10 7a13.2 13.2 0 0 1-1.67 2.68" />
      <path d="M6.61 6.61A13.5 13.5 0 0 0 2 12s3.5 7 10 7a9.7 9.7 0 0 0 5.39-1.61" />
      <path d="M2 2l20 20" />
    </svg>
  );
}

export function UserIcon({ className }: IconProps): JSX.Element {
  return (
    <svg {...ICON_PROPS} className={className}>
      <circle cx="12" cy="8" r="4" />
      <path d="M5 20a7 7 0 0 1 14 0" />
    </svg>
  );
}

export function ShieldIcon({ className }: IconProps): JSX.Element {
  return (
    <svg {...ICON_PROPS} className={className}>
      <path d="M12 3 5 6v6c0 4.5 3 7.8 7 9 4-1.2 7-4.5 7-9V6z" />
    </svg>
  );
}

export function LogOutIcon({ className }: IconProps): JSX.Element {
  return (
    <svg {...ICON_PROPS} className={className}>
      <path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4" />
      <path d="m16 17 5-5-5-5" />
      <path d="M21 12H9" />
    </svg>
  );
}

export function MessageSquareIcon({ className }: IconProps): JSX.Element {
  return (
    <svg {...ICON_PROPS} className={className}>
      <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" />
    </svg>
  );
}

export function BookmarkIcon({ className }: IconProps): JSX.Element {
  return (
    <svg {...ICON_PROPS} className={className}>
      <path d="m19 21-7-4-7 4V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2z" />
    </svg>
  );
}

export function UsersIcon({ className }: IconProps): JSX.Element {
  return (
    <svg {...ICON_PROPS} className={className}>
      <path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2" />
      <circle cx="9" cy="7" r="4" />
      <path d="M22 21v-2a4 4 0 0 0-3-3.87" />
      <path d="M16 3.13a4 4 0 0 1 0 7.75" />
    </svg>
  );
}

export function HistoryIcon({ className }: IconProps): JSX.Element {
  return (
    <svg {...ICON_PROPS} className={className}>
      <path d="M3 12a9 9 0 1 0 3-6.7L3 8" />
      <path d="M3 3v5h5" />
      <path d="M12 7v5l3 2" />
    </svg>
  );
}
