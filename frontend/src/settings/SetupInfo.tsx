import { useId, useState, type ReactNode } from "react";

export function SetupInfo({ label, children }: { label: string; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  return <div className="setup-info">
    <button type="button" aria-label={label} aria-expanded={open} aria-controls={id}
      className="setup-info-button" onClick={() => setOpen(!open)}>ⓘ</button>
    <div hidden={!open} id={id} className="setup-info-panel">{children}</div>
  </div>;
}
