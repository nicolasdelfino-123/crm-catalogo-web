import { useEffect, useState } from "react";
import { Moon, Sun } from "lucide-react";

export default function ThemeToggle() {
  const [theme, setTheme] = useState(() => document.documentElement.dataset.theme || "light");

  useEffect(() => {
    const sync = () => setTheme(document.documentElement.dataset.theme || "light");
    window.addEventListener("crm-theme-changed", sync);
    return () => window.removeEventListener("crm-theme-changed", sync);
  }, []);

  function toggle() {
    const next = theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    try { localStorage.setItem("crm-theme", next); } catch { /* Theme works without storage. */ }
    window.dispatchEvent(new Event("crm-theme-changed"));
  }

  const dark = theme === "dark";
  const label = dark ? "Cambiar a modo día" : "Cambiar a modo noche";
  return (
    <button type="button" className="theme-toggle" onClick={toggle} title={label}
      aria-label={label} aria-pressed={dark}>
      {dark ? <Sun size={17} /> : <Moon size={17} />}
      <span>{dark ? "Modo día" : "Modo noche"}</span>
    </button>
  );
}
