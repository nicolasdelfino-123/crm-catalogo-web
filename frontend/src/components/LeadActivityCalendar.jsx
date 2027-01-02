import { useCallback, useEffect, useRef, useState } from "react";

const currentMonth = () => new Intl.DateTimeFormat("en-CA", { timeZone: "America/Argentina/Cordoba", year: "numeric", month: "2-digit" }).format(new Date());
const weekdays = ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"];

export default function LeadActivityCalendar({ api }) {
  const [month, setMonth] = useState(currentMonth);
  const [days, setDays] = useState([]);
  const [error, setError] = useState(false);
  const [selected, setSelected] = useState("");
  const [busy, setBusy] = useState(false);
  const requestVersion = useRef(0);
  const load = useCallback(async () => {
    const version = ++requestVersion.current;
    if (!month) { setDays([]); return; }
    try { const data = await api(`/shared-contacts/activity-calendar?month=${encodeURIComponent(month)}`); if (version === requestVersion.current) { setDays(data.days); setError(false); } }
    catch { if (version === requestVersion.current) { setDays([]); setError(true); } }
  }, [api, month]);
  useEffect(() => {
    let active = true;
    const versionRef = requestVersion;
    const refresh = () => { if (active) load(); };
    const timer = window.setTimeout(refresh, 0);
    window.addEventListener("focus", refresh);
    window.addEventListener("crm-leads-updated", refresh);
    return () => { active = false; versionRef.current++; window.clearTimeout(timer); window.removeEventListener("focus", refresh); window.removeEventListener("crm-leads-updated", refresh); };
  }, [load]);
  const [year, number] = month.split("-").map(Number);
  const valid = /^\d{4}-\d{2}$/.test(month) && number >= 1 && number <= 12;
  const offset = valid ? (new Date(Date.UTC(year, number - 1, 1)).getUTCDay() + 6) % 7 : 0;
  const length = valid ? new Date(Date.UTC(year, number, 0)).getUTCDate() : 0;
  const activityByDay = new Map(days.map((item) => [item.date, item]));
  const selectedDay = activityByDay.get(selected);
  async function toggleMark() {
    if (!selectedDay || busy) return;
    setBusy(true); setError(false);
    try {
      await api(`/shared-contacts/activity-calendar/${selected}`, { method: "PUT", body: JSON.stringify({ hidden: !selectedDay.hidden }) });
      await load();
    } catch { setError(true); }
    finally { setBusy(false); }
  }
  return <section className="leads-card lead-calendar">
    <details className="leads-collapsible">
    <summary><h3>Calendario de contactos</h3></summary>
    <p>Cada número indica los contactos agregados manualmente ese día, sumando todas las redes. Las importaciones no cuentan.</p>
    <label className="leads-date">Mes <input type="month" value={month} onChange={(event) => { setDays([]); setSelected(""); setMonth(event.target.value); }} /></label>
    {error && <p className="leads-error" role="alert">No se pudo cargar el calendario. Intentá de nuevo.</p>}
    <div className="lead-calendar-grid" aria-label="Calendario mensual de contactos">
      {weekdays.map((weekday) => <strong key={weekday}>{weekday}</strong>)}
      {Array.from({ length: offset }, (_, i) => <span key={`blank-${i}`} />)}
      {Array.from({ length }, (_, i) => {
        const value = `${month}-${String(i + 1).padStart(2, "0")}`;
        const activity = activityByDay.get(value);
        if (!activity) return <span key={value} className="lead-calendar-day" aria-label={`${i + 1}: sin contactos registrados`}>{i + 1}</span>;
        return <button type="button" key={value} className={activity.hidden ? "lead-calendar-day" : "lead-calendar-active"} aria-pressed={selected === value} aria-label={`${i + 1}: ${activity.count} contactos${activity.hidden ? ", marca oculta" : ""}`} onClick={() => setSelected(value)}><span>{i + 1}</span><small>{activity.count}</small></button>;
      })}
    </div>
    {selectedDay && <div className="lead-calendar-selection"><p>{selected.split("-").reverse().join("/")} · {selectedDay.count} {selectedDay.count === 1 ? "contacto agregado" : "contactos agregados"}</p><button type="button" className="secondary small" disabled={busy} onClick={toggleMark}>{selectedDay.hidden ? "Volver a marcar en verde" : "Sacar marca verde"}</button></div>}
    </details>
  </section>;
}
