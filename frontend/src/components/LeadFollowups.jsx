import { useCallback, useEffect, useRef, useState } from "react";

const statuses = { interesado: "Interesado", demo: "Vio la demo", mas_tarde: "Contactar más adelante", pendiente: "Pendiente de respuesta" };
const today = () => new Intl.DateTimeFormat("en-CA", { timeZone: "America/Argentina/Cordoba", year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date());
const empty = () => ({ name: "", platform: "instagram", status: "interesado", comment: "", contact_date: today(), followup_date: "" });
const day = (value) => value ? new Date(`${value}T12:00:00`).toLocaleDateString("es-AR") : "Sin fecha";
const weekBounds = (value) => {
  if (!/^\d{4}-W\d{2}$/.test(value)) return null;
  const [year, week] = value.split("-W").map(Number);
  const jan4 = new Date(Date.UTC(year, 0, 4));
  const monday = new Date(jan4);
  monday.setUTCDate(jan4.getUTCDate() - (jan4.getUTCDay() + 6) % 7 + (week - 1) * 7);
  const sunday = new Date(monday);
  sunday.setUTCDate(monday.getUTCDate() + 6);
  return [monday.toISOString().slice(0, 10), sunday.toISOString().slice(0, 10)];
};

export default function LeadFollowups({ api }) {
  const formRef = useRef(null);
  const [items, setItems] = useState([]);
  const [form, setForm] = useState(empty);
  const [editing, setEditing] = useState(null);
  const [filter, setFilter] = useState({ q: "", platform: "", status: "", created: "", contact: "", week: "", month: "", next: "" });
  const [expanded, setExpanded] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const load = useCallback(async () => {
    try { setItems(await api("/shared-contacts/followups")); setError(""); }
    catch (err) { setError(err.message); }
  }, [api]);
  useEffect(() => { const timer = window.setTimeout(load, 0); window.addEventListener("focus", load); return () => { window.clearTimeout(timer); window.removeEventListener("focus", load); }; }, [load]);
  const change = (key, value) => setForm((current) => ({ ...current, [key]: value }));
  async function save(event) {
    event.preventDefault(); setBusy(true); setError("");
    try {
      await api(`/shared-contacts/followups${editing ? `/${editing}` : ""}`, { method: editing ? "PUT" : "POST", body: JSON.stringify(form) });
      const contactDate = form.contact_date;
      setForm(empty()); setEditing(null); await load();
      window.dispatchEvent(new CustomEvent("crm-followup-saved", { detail: { contactDate } }));
      window.dispatchEvent(new Event("crm-leads-updated"));
    } catch (err) { setError(err.message); }
    finally { setBusy(false); }
  }
  async function remove(item) {
    if (busy || !window.confirm(`¿Eliminar el seguimiento de ${item.name}?`)) return;
    setBusy(true); setError("");
    try {
      await api(`/shared-contacts/followups/${item.id}`, { method: "DELETE" });
      if (editing === item.id) { setEditing(null); setForm(empty()); }
      await load(); window.dispatchEvent(new Event("crm-leads-updated"));
    } catch (err) { setError(err.message); }
    finally { setBusy(false); }
  }
  const week = weekBounds(filter.week);
  const visible = items.filter((item) => item.name.toLocaleLowerCase().includes(filter.q.toLocaleLowerCase()) && (!filter.platform || item.platform === filter.platform) && (!filter.status || item.status === filter.status) && (!filter.created || new Intl.DateTimeFormat("en-CA", { timeZone: "America/Argentina/Cordoba", year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date(item.created_at)) === filter.created) && (!filter.contact || item.contact_date === filter.contact) && (!week || (item.contact_date >= week[0] && item.contact_date <= week[1])) && (!filter.month || item.contact_date.startsWith(filter.month)) && (!filter.next || item.followup_date === filter.next)).sort((a, b) => (a.followup_date || "9999").localeCompare(b.followup_date || "9999") || b.created_at.localeCompare(a.created_at));
  return <>
  <section className="leads-card lead-followups">
    <div className="lead-followup-heading"><div><h3>{editing ? "Editar seguimiento" : "Nuevo seguimiento"}</h3><p>{editing ? "Actualizá los datos y guardá los cambios." : "Guardá el estado y las notas de un contacto para retomarlo más adelante."}</p></div><span className="lead-followup-step">{editing ? "Editando" : "Agregar"}</span></div>
    <form ref={formRef} className="lead-followup-form" onSubmit={save}>
      <label>Red<select disabled={Boolean(editing)} value={form.platform} onChange={(e) => change("platform", e.target.value)}><option value="instagram">Instagram</option><option value="facebook">Facebook</option></select></label>
      <label>Contacto<input required disabled={Boolean(editing)} maxLength={300} value={form.name} onChange={(e) => change("name", e.target.value)} placeholder="Nombre o usuario" /></label>
      <label>Estado<select value={form.status} onChange={(e) => change("status", e.target.value)}>{Object.entries(statuses).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label>
      <label>Fecha de contacto<input type="date" required value={form.contact_date} onChange={(e) => change("contact_date", e.target.value)} /></label>
      <label>Próximo contacto (opcional)<input type="date" value={form.followup_date} onChange={(e) => change("followup_date", e.target.value)} /></label>
      <label className="lead-followup-comment">Comentario<textarea required maxLength={5000} rows={3} value={form.comment} onChange={(e) => change("comment", e.target.value)} placeholder="¿En qué quedó la conversación?" /></label>
      <div><button className="primary" disabled={busy}>{editing ? "Guardar cambios" : "Guardar seguimiento"}</button> {editing && <button type="button" className="secondary" onClick={() => { setEditing(null); setForm(empty()); }}>Cancelar edición</button>}</div>
    </form>
    {error && <p className="leads-error" role="alert">{error}</p>}
  </section>
  <section className="leads-card lead-followup-list">
    <div className="lead-followup-heading"><div><h3>Lista de seguimientos</h3><p>Buscá tus contactos guardados y revisá cuándo volver a escribirles.</p></div><span className="lead-followup-step">{visible.length} {visible.length === 1 ? "resultado" : "resultados"}</span></div>
    <p className="lead-filter-title">Filtrar seguimientos</p>
    <div className="lead-followup-filters">
      <label>Buscar contacto<input value={filter.q} onChange={(e) => setFilter({ ...filter, q: e.target.value })} /></label>
      <label>Red<select value={filter.platform} onChange={(e) => setFilter({ ...filter, platform: e.target.value })}><option value="">Todas</option><option value="instagram">Instagram</option><option value="facebook">Facebook</option></select></label>
      <label>Estado<select value={filter.status} onChange={(e) => setFilter({ ...filter, status: e.target.value })}><option value="">Todos</option>{Object.entries(statuses).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label>
      <label>Fecha de carga<input type="date" value={filter.created} onChange={(e) => setFilter({ ...filter, created: e.target.value })} /></label>
      <label>Fecha de contacto<input type="date" value={filter.contact} onChange={(e) => setFilter({ ...filter, contact: e.target.value, week: "", month: "" })} /></label>
      <label>Semana de contacto<input type="week" value={filter.week} onChange={(e) => setFilter({ ...filter, week: e.target.value, month: "", contact: "" })} /></label>
      <label>Mes de contacto<input type="month" value={filter.month} onChange={(e) => setFilter({ ...filter, month: e.target.value, week: "", contact: "" })} /></label>
      <label>Próximo contacto<input type="date" value={filter.next} onChange={(e) => setFilter({ ...filter, next: e.target.value })} /></label>
    </div>
    <button type="button" className="secondary small" aria-expanded={expanded} aria-controls="lead-followup-results" onClick={() => setExpanded((current) => !current)}>{expanded ? "Compactar lista" : "Ver seguimientos"} ({visible.length})</button>
    <div id="lead-followup-results" hidden={!expanded}>
    {!visible.length && <p>No hay seguimientos para mostrar.</p>}
    {visible.map((item) => <article className="lead-followup-item" key={item.id}>
      <div className="lead-followup-item-heading"><strong>{item.name}</strong><span>{item.platform === "instagram" ? "Instagram" : "Facebook"} · {statuses[item.status]}</span></div>
      <p>{item.comment}</p><small>Contacto: {day(item.contact_date)} · Próximo contacto: {day(item.followup_date)} · Cargado por {item.created_by} el {new Date(item.created_at).toLocaleDateString("es-AR", { timeZone: "America/Argentina/Cordoba" })}</small>
      <div><button type="button" className="secondary small" onClick={() => { setEditing(item.id); setForm({ name: item.name, platform: item.platform, status: item.status, comment: item.comment, contact_date: item.contact_date, followup_date: item.followup_date || "" }); formRef.current?.scrollIntoView({ behavior: "smooth", block: "center" }); }}>Editar</button>{" "}<button type="button" className="secondary small" disabled={busy} onClick={() => remove(item)}>Eliminar</button></div>
    </article>)}
    </div>
  </section>
  </>;
}
