import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Search, MessageSquareText, ChevronRight, ChevronDown, X, Users, FileText } from "lucide-react";

const dateFormatter = new Intl.DateTimeFormat("es-AR", {
  day: "2-digit", month: "2-digit", year: "numeric", timeZone: "UTC",
});
const formatDate = (value) => value
  ? dateFormatter.format(new Date(`${value.slice(0, 10)}T12:00:00Z`))
  : "Sin fecha";

const statusLabels = { active: "Activo", at_risk: "En riesgo", cancelled: "Dado de baja", paused: "Pausado", no_signup: "Sin alta" };

export default function SalesConversationsPage({ api, Editor, decodeSalesProcess, allowShared = false, active, acquisitionOptions, acquisitionLabel }) {
  const [shared, setShared] = useState(allowShared);
  const requestVersion = useRef(0);
  const [clients, setClients] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState("all");
  const [selected, setSelected] = useState(null);
  const [dirty, setDirty] = useState(false);
  const [marksView, setMarksView] = useState(null);
  const [expandedMarks, setExpandedMarks] = useState({});
  const [acquisitionModal, setAcquisitionModal] = useState(false);
  const [acquisitionFilter, setAcquisitionFilter] = useState("all");
  const [savingAcquisition, setSavingAcquisition] = useState(null);
  const [acquisitionError, setAcquisitionError] = useState("");
  async function saveAcquisition(client, value) {
    if (!value || !window.confirm("Esto se guardará en la ficha del cliente también. ¿Querés continuar?")) return;
    setSavingAcquisition(client.id);
    setAcquisitionError("");
    try {
      await api(`/clients/${client.id}`, { method: "PATCH", body: JSON.stringify({ acquisition_source: value }) });
      setClients((previous) => previous.map((item) => item.id === client.id ? { ...item, acquisition_source: value } : item));
    } catch (err) { setAcquisitionError(err.message); }
    finally { setSavingAcquisition(null); }
  }
  const marks = useMemo(() => {
    const result = { cierre: [], precio: [], objecion: [], recontacto: [], sena: [] };
    clients.forEach((client) => {
      if (!client.conversation_content?.startsWith("__RICH_TEXT__")) return;
      const template = document.createElement("template");
      template.innerHTML = client.conversation_content.slice("__RICH_TEXT__".length);
      template.content.querySelectorAll("span[data-sales-mark]").forEach((node) => {
        const kind = node.getAttribute("data-sales-mark");
        // Las marcas anidadas de un mismo tipo pertenecen a la marca exterior.
        if (node.parentElement?.closest(`[data-sales-mark="${kind}"]`)) return;
        function markedText(element) {
          return [...element.childNodes].map((child) => {
            if (child.nodeType === Node.TEXT_NODE) return child.textContent;
            if (child.nodeType !== Node.ELEMENT_NODE) return "";
            if (child.tagName === "BR") return "\n";
            return markedText(child);
          }).join("");
        }
        const text = markedText(node).trim();
        if (result[kind] && text) result[kind].push({ client, text });
      });
    });
    return result;
  }, [clients]);
  const load = useCallback(async () => {
    const version = ++requestVersion.current;
    try {
      const result = await api(shared ? "/shared-sales-conversations" : "/sales-conversations");
      if (version !== requestVersion.current) return;
      setClients(result);
      setError("");
    } catch (err) { if (version === requestVersion.current) setError(err.message); }
    finally { if (version === requestVersion.current) setLoading(false); }
  }, [api, shared]);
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
  const markedClients = useMemo(() => Object.fromEntries(
    Object.entries(marks).map(([kind, entries]) => [kind, new Set(entries.map((entry) => entry.client.id))])
  ), [marks]);
  const acquisitionChannels = [...new Set([...acquisitionOptions.map(([value]) => value), ...clients.map((client) => client.acquisition_source).filter(Boolean)])];
  const savedCount = clients.filter((client) => client.has_conversation).length;
  const allMarksExpanded = marksView && marks[marksView].length > 0 && marks[marksView].every((mark, index) => expandedMarks[`${marksView}-${mark.client.id}-${index}`]);
  function toggleAllMarks() {
    setExpandedMarks((previous) => {
      const next = { ...previous };
      marks[marksView].forEach((mark, index) => { next[`${marksView}-${mark.client.id}-${index}`] = !allMarksExpanded; });
      return next;
    });
  }
  const current = clients.find((client) => client.id === selected);
  function closeConversation() {
    if (dirty && !window.confirm("Tenés cambios sin guardar. ¿Querés cerrar de todos modos?")) return;
    setDirty(false);
    setSelected(null);
  }
  function changeLibrary(nextShared) {
    if (nextShared === shared) return;
    if (dirty && !window.confirm("Tenés cambios sin guardar. ¿Querés cambiar de biblioteca?")) return;
    requestVersion.current++;
    setDirty(false); setSelected(null); setClients([]); setLoading(true);
    setQuery(""); setFilter("all"); setMarksView(null); setShared(nextShared);
  }
  return <section className="page sales-library">
    {allowShared && <div className="sales-library-switch" role="group" aria-label="Biblioteca de conversaciones">
      <button type="button" className={shared ? "primary" : "secondary"} aria-pressed={shared} onClick={() => changeLibrary(true)}>Conversaciones compartidas</button>
      <button type="button" className={!shared ? "primary" : "secondary"} aria-pressed={!shared} onClick={() => changeLibrary(false)}>Mis conversaciones</button>
    </div>}
    {shared && <p>Conversaciones del administrador · Solo lectura</p>}
    <div className="sales-library-hero"><div><span className="sales-library-eyebrow">Biblioteca comercial</span><h2>Conversaciones de venta</h2><p>Guardá las conversaciones de tus ventas y compartí ejemplos con tu equipo.</p></div><div className="sales-library-cards"><button type="button" className="sales-library-count sales-count-acquisition" onClick={() => setAcquisitionModal(true)}><div><strong>{clients.filter((client) => client.acquisition_source).length}</strong><span>Adquirido por</span></div></button><button type="button" className="sales-library-count" onClick={() => { setMarksView(null); setFilter("saved"); setQuery(""); }}><FileText size={20} /><div><strong>{savedCount}</strong><span>conversaciones guardadas</span></div></button><button type="button" className="sales-library-count sales-count-cierre" aria-pressed={marksView === "cierre"} onClick={() => setMarksView(marksView === "cierre" ? null : "cierre")}><div><strong>{marks.cierre.length}</strong><span>Cierres</span></div></button><button type="button" className="sales-library-count sales-count-precio" aria-pressed={marksView === "precio"} onClick={() => setMarksView(marksView === "precio" ? null : "precio")}><div><strong>{marks.precio.length}</strong><span>Precios</span></div></button><button type="button" className="sales-library-count sales-count-objecion" aria-pressed={marksView === "objecion"} onClick={() => setMarksView(marksView === "objecion" ? null : "objecion")}><div><strong>{marks.objecion.length}</strong><span>Objeciones</span></div></button><button type="button" className="sales-library-count sales-count-recontacto" aria-pressed={marksView === "recontacto"} onClick={() => setMarksView(marksView === "recontacto" ? null : "recontacto")}><div><strong>{marks.recontacto.length}</strong><span>Recontactos</span></div></button><button type="button" className="sales-library-count sales-count-sena" aria-pressed={marksView === "sena"} onClick={() => setMarksView(marksView === "sena" ? null : "sena")}><div><strong>{marks.sena.length}</strong><span>Señas</span></div></button></div></div>
    {marksView && <div className="sales-marks-list"><div className="sales-library-list-head"><div>{marksView === "cierre" ? "Cierres guardados" : marksView === "precio" ? "Precios guardados" : marksView === "objecion" ? "Objeciones guardadas" : marksView === "recontacto" ? "Recontactos guardados" : "Señas guardadas"} <span>{marks[marksView].length}</span></div><div className="sales-marks-actions"><button type="button" className="text-btn" onClick={toggleAllMarks} disabled={!marks[marksView].length}>{allMarksExpanded ? "Compactar todos" : "Desplegar todos"}</button><button type="button" className="text-btn" onClick={() => setMarksView(null)}>Cerrar</button></div></div>{marks[marksView].length ? marks[marksView].map((mark, index) => {
      const key = `${marksView}-${mark.client.id}-${index}`;
      const expanded = !!expandedMarks[key];
      return <div className="sales-mark-entry" key={key}><button type="button" className="sales-mark-toggle" aria-expanded={expanded} onClick={() => setExpandedMarks((previous) => ({ ...previous, [key]: !previous[key] }))}><span><strong>{mark.client.name}</strong> · {mark.client.business_name}</span>{expanded ? <ChevronDown size={18} /> : <ChevronRight size={18} />}</button>{expanded && <div className="sales-mark-row"><span data-sales-mark={marksView}>{mark.text}</span><button type="button" className="text-btn sales-mark-open" onClick={() => setSelected(mark.client.id)}>Abrir conversación</button></div>}</div>;
    }) : <p className="sales-library-empty">Todavía no hay textos marcados. Seleccioná texto en una conversación, marcálo y guardá el proceso.</p>}</div>}
    {acquisitionError && <p role="alert" className="sales-acquisition-error">{acquisitionError}</p>}
    <div className="sales-library-tools"><label className="sales-library-search"><Search size={18} /><span className="sr-only">Buscar cliente o negocio</span><input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Buscar cliente o negocio..." /></label><label className="sales-library-filter"><span>Mostrar</span><select value={filter} onChange={(event) => setFilter(event.target.value)}><option value="all">Todos los clientes</option><option value="saved">Con conversación</option><option value="missing">Sin conversación</option>{!shared && <><option value="active">Activos</option><option value="cancelled">Dados de baja</option><option value="at_risk">En riesgo</option><option value="paused">Pausados</option><option value="no_signup">Sin alta</option></>}</select></label></div>
    <div className="sales-library-list"><div className="sales-library-list-head"><div><Users size={16} /> Clientes vendidos <span>{visible.length}</span></div><small>Elegí un cliente para ver o cargar su conversación</small></div>
      {loading ? <p className="sales-library-empty">Cargando clientes…</p> : error ? <p className="sales-library-empty" role="alert">{error} <button className="text-btn" onClick={load}>Reintentar</button></p> : !visible.length ? <p className="sales-library-empty">No se encontraron clientes con esos filtros.</p> : visible.map((client) => <div className="sales-library-row" key={client.id}><span className="sales-library-avatar">{client.name.trim().slice(0, 1).toUpperCase()}</span><button type="button" className="sales-library-name sales-client-open" onClick={() => setSelected(client.id)}><strong>{client.name}</strong><small>{client.business_name}</small></button>{!shared && <span className={`sales-library-status status-${client.status}`}>{statusLabels[client.status] || client.status}</span>}<span className={`sales-library-saved ${client.has_conversation ? "is-saved" : ""}`}><MessageSquareText size={15} />{client.has_conversation ? "Guardada" : "Sin cargar"}</span><span className="sales-client-dates"><span><small>Fecha de venta</small>{client.sale_date ? <time dateTime={client.sale_date}>{formatDate(client.sale_date)}</time> : <span>Sin fecha</span>}</span><span><small>Fecha de alta</small>{client.signup_date ? <time dateTime={client.signup_date}>{formatDate(client.signup_date)}</time> : <span>{!shared && client.status === "no_signup" ? "Sin alta" : "Sin fecha"}</span>}</span></span><span className="sales-acquisition-cell"><small>Adquirido por</small>{client.acquisition_source ? <strong>{acquisitionLabel(client.acquisition_source)}</strong> : shared ? <span>Sin registrar</span> : <select aria-label={`Canal de adquisición de ${client.name}`} value="" disabled={savingAcquisition === client.id} onChange={(event) => saveAcquisition(client, event.target.value)}><option value="">Seleccionar canal</option>{acquisitionOptions.map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select>}</span><span className="sales-client-marks">{[["cierre", "Cierre"], ["precio", "Precio"], ["objecion", "Objeción"], ["recontacto", "Recontacto"], ["sena", "Seña"]].map(([kind, label]) => { const present = markedClients[kind].has(client.id); return <span className="sales-client-mark" key={kind} title={`${label}: ${present ? "marcado" : "falta"}`}><span className={`sales-mark-dot ${present ? `dot-${kind}` : "dot-missing"}`} aria-hidden="true" /><span>{label}</span><span className="sr-only">: {present ? "marcado" : "falta"}</span></span>; })}</span><button type="button" className="sales-client-arrow" aria-label={`Abrir conversación de ${client.name}`} onClick={() => setSelected(client.id)}><ChevronRight size={18} className="sales-library-chevron" /></button></div>)}
    </div>
    {acquisitionModal && <div className="modal-layer sales-library-modal-layer" onMouseDown={(event) => { if (event.target === event.currentTarget) setAcquisitionModal(false); }}><section className="sales-library-modal" role="dialog" aria-modal="true" aria-labelledby="acquisition-dialog-title"><div className="sales-library-modal-head"><div><h2 id="acquisition-dialog-title">Adquirido por</h2><p>Clientes vendidos por canal de adquisición</p></div><button type="button" className="icon-btn" aria-label="Cerrar" onClick={() => setAcquisitionModal(false)}><X /></button></div><div className="sales-acquisition-summary"><label>Canal <select value={acquisitionFilter} onChange={(event) => setAcquisitionFilter(event.target.value)}><option value="all">Todos los canales</option>{acquisitionChannels.map((channel) => <option key={channel} value={channel}>{acquisitionLabel(channel)}</option>)}<option value="__missing">Sin registrar</option></select></label>{[...acquisitionChannels, "__missing"].filter((channel) => acquisitionFilter === "all" || acquisitionFilter === channel).map((channel) => { const group = clients.filter((client) => channel === "__missing" ? !client.acquisition_source : client.acquisition_source === channel); return <div className="sales-acquisition-group" key={channel}><strong>{channel === "__missing" ? "Sin registrar" : acquisitionLabel(channel)} · {group.length}</strong>{group.length > 0 && <p>{group.map((client) => client.name).join(", ")}</p>}</div>; })}</div></section></div>}
    {current && <div className="modal-layer sales-library-modal-layer" onMouseDown={(event) => { if (event.target === event.currentTarget) closeConversation(); }}><section className="sales-library-modal" role="dialog" aria-modal="true" aria-labelledby="sales-dialog-title"><div className="sales-library-modal-head"><div><span className="sales-library-eyebrow">Conversación de venta</span><h2 id="sales-dialog-title">{current.name}</h2><p>{current.business_name}{!shared && <> · <span className={`sales-library-status status-${current.status}`}>{statusLabels[current.status] || current.status}</span></>}</p></div><button type="button" className="icon-btn" aria-label="Cerrar conversación" onClick={closeConversation}><X /></button></div>{shared ? <div className="sales-process-editor" aria-label="Conversación compartida, solo lectura" dangerouslySetInnerHTML={{ __html: decodeSalesProcess(current.conversation_content || "") }} /> : <Editor key={current.id} clientId={current.id} onDirtyChange={setDirty} />}</section></div>}
  </section>;
}
