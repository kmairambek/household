import {
  Baby,
  Bell,
  BookOpen,
  Briefcase,
  Cake,
  Calendar,
  Camera,
  Car,
  ChartColumn,
  Clock,
  Dumbbell,
  Files,
  Film,
  Gift,
  GraduationCap,
  Hammer,
  Heart,
  Home,
  Image,
  Key,
  Leaf,
  Lightbulb,
  List,
  MapPin,
  Music,
  Package,
  PawPrint,
  Phone,
  PiggyBank,
  Pill,
  Plane,
  ShoppingCart,
  SquareCheck,
  Star,
  Table2,
  Users,
  Utensils,
  Wallet,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { t } from "./i18n";

/** The same names as ICONS in household_sdk/contracts.py; a test compares them. */
export const icons: Record<string, LucideIcon> = {
  table: Table2,
  home: Home,
  users: Users,
  heart: Heart,
  book: BookOpen,
  film: Film,
  music: Music,
  camera: Camera,
  image: Image,
  files: Files,
  wallet: Wallet,
  "piggy-bank": PiggyBank,
  "shopping-cart": ShoppingCart,
  package: Package,
  utensils: Utensils,
  car: Car,
  plane: Plane,
  "map-pin": MapPin,
  calendar: Calendar,
  clock: Clock,
  bell: Bell,
  "check-square": SquareCheck,
  list: List,
  star: Star,
  gift: Gift,
  cake: Cake,
  leaf: Leaf,
  "paw-print": PawPrint,
  baby: Baby,
  "graduation-cap": GraduationCap,
  dumbbell: Dumbbell,
  pill: Pill,
  hammer: Hammer,
  key: Key,
  phone: Phone,
  briefcase: Briefcase,
  chart: ChartColumn,
  lightbulb: Lightbulb,
};

export function PageIcon({
  name,
  size = 18,
}: {
  name?: string | null;
  size?: number;
}) {
  const Drawing = icons[name ?? ""] ?? Table2;
  return <Drawing size={size} aria-hidden="true" />;
}

export function IconPicker({
  value,
  onChange,
}: {
  value: string | null;
  onChange: (name: string) => void;
}) {
  return (
    <fieldset className="icon-picker">
      <legend>{t("icon.choose")}</legend>
      {Object.keys(icons).map((name) => (
        <button
          type="button"
          key={name}
          aria-pressed={(value ?? "table") === name}
          aria-label={name.replaceAll("-", " ")}
          onClick={() => onChange(name)}
        >
          <PageIcon name={name} />
        </button>
      ))}
    </fieldset>
  );
}
