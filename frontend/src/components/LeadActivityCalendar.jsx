import { useCallback, useEffect, useRef, useState } from "react";

const currentMonth = () => new Intl.DateTimeFormat("en-CA", { timeZone: "America/Argentina/Cordoba", year: "numeric", month: "2-digit" }).format(new Date());
const weekdays = ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"];

export default function LeadActivityCalendar({ api }) {
  const [month, setMonth] = useState(currentMonth);
  const [mode, setMode] = useState("contactados");
  const [days, setDays] = useState([]);
  const [error, setError] = useState(false);
  const [selected, setSelected] = useState("");
  const [busy, setBusy] = useState(false);
  const [period, setPeriod] = useState("month");
  const [week, setWeek] = useState("");
  const [summary, setSummary] = useState(null);
  const [summaryError, setSummaryError] = useState(false);
  const requestVersion = useRef(0);
  const summaryVersion = useRef(0);
  const calendarDetails = useRef(null);
  useEffect(() => {
    const onFollowupSaved = (event) => {
      const date = event.detail?.contactDate;
      if (!/^\d{4}-\d{2}-\d{2}$/.test(date || "")) return;
      if (calendarDetails.current) calendarDetails.current.open = true;
      setMode("contactados"); setMonth(date.slice(0, 7)); setPeriod("month"); setSelected(date);
    };
    window.addEventListener("crm-followup-saved", onFollowupSaved);
    return () => window.removeEventListener("crm-followup-saved", onFollowupSaved);
  }, []);
  const load = useCallback(async () => {
    const version = ++requestVersion.current;
    if (!month) { setDays([]); return; }
    try { const data = await api(`/shared-contacts/activity-calendar?month=${encodeURIComponent(month)}&mode=${mode}`); if (version === requestVersion.current) { setDays(data.days); setError(false); } }
    catch { if (version === requestVersion.current) { setDays([]); setError(true); } }
  }, [api, month, mode]);
  useEffect(() => {
    let active = true;
    const versionRef = requestVersion;
    const refresh = () => { if (active) load(); };
    const timer = window.setTimeout(refresh, 0);
    window.addEventListener("focus", refresh);
    window.addEventListener("crm-leads-updated", refresh);
    return () => { active = false; versionRef.current++; window.clearTimeout(timer); window.removeEventListener("focus", refresh); window.removeEventListener("crm-leads-updated", refresh); };
  }, [load]);
  const loadSummary = useCallback(async () => {
    const version = ++summaryVersion.current;
    const value = period === "month" ? month : week;
    if (!value) { setSummary(null); setSummaryError(false); return; }
    try {
      const data = await api(`/shared-contacts/activity-summary?${period}=${encodeURIComponent(value)}&mode=${mode}`);
      if (version === summaryVersion.current) { setSummary(data); setSummaryError(false); }
    } catch {
      if (version === summaryVersion.current) { setSummary(null); setSummaryError(true); }
    }
  }, [api, month, period, week, mode]);
  useEffect(() => {
    const versionRef = summaryVersion;
    const timer = window.setTimeout(loadSummary, 0);
    window.addEventListener("focus", loadSummary);
    window.addEventListener("crm-leads-updated", loadSummary);
    return () => { versionRef.current++; window.clearTimeout(timer); window.removeEventListener("focus", loadSummary); window.removeEventListener("crm-leads-updated", loadSummary); };
  }, [loadSummary]);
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
  async function resetDay() {
    if (!selectedDay || busy || !window.confirm("¿Poner en cero el calendario para este día? Los contactos guardados no se borrarán.")) return;
    setBusy(true); setError(false);
    try {
      await api(`/shared-contacts/activity-calendar/${selected}/reset`, { method: "POST" });
      setSelected(""); await Promise.all([load(), loadSummary()]);
    } catch { setError(true); }
    finally { setBusy(false); }
  }
  return <section className="leads-card lead-calendar">
    <details ref={calendarDetails} className="leads-collapsible">
    <summary><h3>Calendario de contactos</h3></summary>
    <p>{mode === "contactados" ? "Contactos agregados manualmente y fechas de contacto guardadas en seguimientos, sumando todas las redes." : "Próximos contactos según la fecha guardada en cada seguimiento."}</p>
    <label className="leads-date">Mostrar <select value={mode} onChange={(event) => { setDays([]); setSelected(""); setSummary(null); setMode(event.target.value); }}><option value="contactados">Contactados</option><option value="recontactos">Recontactos</option></select></label>{" "}
    <label className="leads-date">Mes <input type="month" value={month} onChange={(event) => { setDays([]); setSelected(""); setSummary(null); setMonth(event.target.value); }} /></label>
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
    {selectedDay && <div className="lead-calendar-selection"><p>{selected.split("-").reverse().join("/")} · {selectedDay.count} {mode === "recontactos" ? (selectedDay.count === 1 ? "recontacto" : "recontactos") : (selectedDay.count === 1 ? "contacto agregado" : "contactos agregados")}</p>{mode === "contactados" && <><button type="button" className="secondary small" disabled={busy} onClick={toggleMark}>{selectedDay.hidden ? "Volver a marcar en verde" : "Sacar marca verde"}</button>{" "}<button type="button" className="secondary small" disabled={busy} onClick={resetDay}>Poner día en cero</button></>}</div>}
    <div className="lead-followup-filters">
      <label>Ver total por<select value={period} onChange={(event) => { setSummary(null); setPeriod(event.target.value); }}><option value="month">Mes completo</option><option value="week">Semana</option></select></label>
      {period === "week" && <label>Semana<input type="week" value={week} onChange={(event) => { setSummary(null); setWeek(event.target.value); }} /></label>}
    </div>
    {period === "week" && !week && <p>Elegí una semana para ver el total.</p>}
    {summaryError && <p className="leads-error" role="alert">No se pudo cargar el total del período.</p>}
    {summary && <p role="status"><strong>Total {period === "month" ? "del mes" : "de la semana"}: {summary.total} {mode === "recontactos" ? (summary.total === 1 ? "recontacto" : "recontactos") : (summary.total === 1 ? "contacto" : "contactos")}</strong> · {summary.start.split("-").reverse().join("/")} al {summary.end.split("-").reverse().join("/")}</p>}
    </details>
  </section>;
}
