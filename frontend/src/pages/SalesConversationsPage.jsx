import { useCallback, useEffect, useMemo, useState } from "react";
import { Search, MessageSquareText, ChevronRight, X, Users, FileText } from "lucide-react";

const statusLabels = { active: "Activo", at_risk: "En riesgo", cancelled: "Dado de baja", paused: "Pausado", no_signup: "Sin alta" };

export default function SalesConversationsPage({ api, Editor, active }) {
  const [clients, setClients] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState("all");
  const [selected, setSelected] = useState(null);
  const [dirty, setDirty] = useState(false);
  const load = useCallback(async () => {
    try {
      const result = await api("/sales-conversations");
      setClients(result);
      setError("");
    } catch (err) { setError(err.message); }
    finally { setLoading(false); }
  }, [api]);
  useEffect(() => { if (!active) return undefined; const timer = window.setTimeout(load, 0); return () => window.clearTimeout(timer); }, [active, load]);
  useEffect(() => {
    window.addEventListener("crm-sales-conversations-updated", load);
    return () => window.removeEventListener("crm-sales-conversations-updated", load);
  }, [load]);
  const visible = useMemo(() => {
    const term = query.trim().toLocaleLowerCase("es");
    return clients.filter((client) => `${client.name} ${client.business_name}`.toLocaleLowerCase("es").includes(term) &&
      (filter === "all" || (filter === "saved" ? client.has_conversation : filter === "missing" ? !client.has_conversation : client.status === filter)));
  }, [clients, query, filter]);
  const savedCount = clients.filter((client) => client.has_conversation).length;
  const current = clients.find((client) => client.id === selected);
  function closeConversation() {
    if (dirty && !window.confirm("Tenés cambios sin guardar. ¿Querés cerrar de todos modos?")) return;
    setDirty(false);
    setSelected(null);
  }
  return <section className="page sales-library">
    <div className="sales-library-hero"><div><span className="sales-library-eyebrow">Biblioteca comercial</span><h2>Conversaciones de venta</h2><p>Guardá las conversaciones de tus ventas y compartí ejemplos con tu equipo.</p></div><div className="sales-library-count"><FileText size={20} /><div><strong>{savedCount}</strong><span>conversaciones guardadas</span></div></div></div>
    <div className="sales-library-tools"><label className="sales-library-search"><Search size={18} /><span className="sr-only">Buscar cliente o negocio</span><input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Buscar cliente o negocio..." /></label><label className="sales-library-filter"><span>Mostrar</span><select value={filter} onChange={(event) => setFilter(event.target.value)}><option value="all">Todos los clientes</option><option value="saved">Con conversación</option><option value="missing">Sin conversación</option><option value="active">Activos</option><option value="cancelled">Dados de baja</option><option value="at_risk">En riesgo</option><option value="paused">Pausados</option><option value="no_signup">Sin alta</option></select></label></div>
    <div className="sales-library-list"><div className="sales-library-list-head"><div><Users size={16} /> Clientes vendidos <span>{visible.length}</span></div><small>Elegí un cliente para ver o cargar su conversación</small></div>
      {loading ? <p className="sales-library-empty">Cargando clientes…</p> : error ? <p className="sales-library-empty" role="alert">{error} <button className="text-btn" onClick={load}>Reintentar</button></p> : !visible.length ? <p className="sales-library-empty">No se encontraron clientes con esos filtros.</p> : visible.map((client) => <button className="sales-library-row" type="button" key={client.id} onClick={() => setSelected(client.id)}><span className="sales-library-avatar">{client.name.trim().slice(0, 1).toUpperCase()}</span><span className="sales-library-name"><strong>{client.name}</strong><small>{client.business_name}</small></span><span className={`sales-library-status status-${client.status}`}>{statusLabels[client.status] || client.status}</span><span className={`sales-library-saved ${client.has_conversation ? "is-saved" : ""}`}><MessageSquareText size={15} />{client.has_conversation ? "Guardada" : "Sin cargar"}</span><ChevronRight size={18} className="sales-library-chevron" /></button>)}
    </div>
    {current && <div className="modal-layer sales-library-modal-layer" onMouseDown={(event) => { if (event.target === event.currentTarget) closeConversation(); }}><section className="sales-library-modal" role="dialog" aria-modal="true" aria-labelledby="sales-dialog-title"><div className="sales-library-modal-head"><div><span className="sales-library-eyebrow">Conversación de venta</span><h2 id="sales-dialog-title">{current.name}</h2><p>{current.business_name} · <span className={`sales-library-status status-${current.status}`}>{statusLabels[current.status] || current.status}</span></p></div><button type="button" className="icon-btn" aria-label="Cerrar conversación" onClick={closeConversation}><X /></button></div><Editor key={current.id} clientId={current.id} onDirtyChange={setDirty} /></section></div>}
  </section>;
}
