import type { ReactNode } from "react";
import { Leaf } from "lucide-react";
export const Icon = ({ children }: { children: ReactNode }) => (
  <span className="icon-box">{children}</span>
);
export function Stat({
  label,
  value,
  note,
  icon,
}: {
  label: string;
  value: number;
  note: string;
  icon: ReactNode;
}) {
  return (
    <div className="stat">
      <div>
        <span>{label}</span>
        <strong>{value}</strong>
        <small>{note}</small>
      </div>
      <Icon>{icon}</Icon>
    </div>
  );
}
export function Empty({ title, detail }: { title: string; detail: string }) {
  return (
    <div className="empty">
      <Leaf size={27} />
      <h3>{title}</h3>
      <p>{detail}</p>
    </div>
  );
}
