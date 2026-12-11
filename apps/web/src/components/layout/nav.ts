import {
  BookOpenText,
  ClipboardCheck,
  FileStack,
  FileText,
  LayoutDashboard,
  type LucideIcon,
  PlugZap,
  Settings,
  TextSearch,
} from "lucide-react";

export interface NavItem {
  href: string;
  label: string;
  icon: LucideIcon;
  badgeKey?: "openReviews";
}

export interface NavGroup {
  label: string;
  items: NavItem[];
}

export const APP_NAV: NavGroup[] = [
  {
    label: "Workspace",
    items: [
      { href: "/dashboard", label: "Dashboard", icon: LayoutDashboard },
      { href: "/questionnaires", label: "Questionnaires", icon: FileStack },
      { href: "/review", label: "Review queue", icon: ClipboardCheck, badgeKey: "openReviews" },
    ],
  },
  {
    label: "Knowledge",
    items: [
      { href: "/library/documents", label: "Documents", icon: FileText },
      { href: "/library/answers", label: "Answer library", icon: BookOpenText },
      { href: "/playground", label: "Search playground", icon: TextSearch },
    ],
  },
  {
    label: "Administration",
    items: [
      { href: "/connectors", label: "Connectors", icon: PlugZap },
      { href: "/settings", label: "Settings", icon: Settings },
    ],
  },
];
