import { useCallback, useEffect, useRef, useState } from "react";
import { Search, Upload, CheckCircle2, AlertTriangle } from "lucide-react";
import LeadFollowups from "../components/LeadFollowups";
import LeadActivityCalendar from "../components/LeadActivityCalendar";

const networkLabel = { instagram: "Instagram", facebook: "Facebook" };

export default function LeadsPage({ api, uploadApiFile, isAdmin }) {
  const [platform, setPlatform] = useState("instagram");
  const [name, setName] = useState("");
  const [result, setResult] = useState(null);
  const [busy, setBusy] = useState(false);
  const [checking, setChecking] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const requestVersion = useRef(0);
  const [file, setFile] = useState(null);
  const [importPlatform, setImportPlatform] = useState("instagram");
  const [sheet, setSheet] = useState("");
  const [sheets, setSheets] = useState([]);
  const [exclude, setExclude] = useState("");
  const [preview, setPreview] = useState(null);
  const [previewPage, setPreviewPage] = useState(0);
  const [importResult, setImportResult] = useState(null);
  const [importBusy, setImportBusy] = useState(false);
  const [importError, setImportError] = useState("");
  const [counts, setCounts] = useState(null);
  const [countsError, setCountsError] = useState(false);
  const [countsLoadedKey, setCountsLoadedKey] = useState("");
  const [periodActionBusy, setPeriodActionBusy] = useState(false);
  const [periodActionMessage, setPeriodActionMessage] = useState("");
  const countsRequestVersion = useRef(0);
  const [countsDate, setCountsDate] = useState(() => new Intl.DateTimeFormat("en-CA", { timeZone: "America/Argentina/Cordoba", year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date()));
  const [countsPeriod, setCountsPeriod] = useState("date");
  const [countsWeek, setCountsWeek] = useState("");
  const [countsMonth, setCountsMonth] = useState("");
  const [resetBusy, setResetBusy] = useState(false);
  const trimmedName = name.trim();
  const looksLikeFacebook = platform === "instagram" && /\s/.test(trimmedName);
  const looksLikeInstagram = platform === "facebook" && trimmedName.length >= 2 && !/\s/.test(trimmedName);

  const refreshCounts = useCallback(async () => {
    const selected = countsPeriod === "week" ? countsWeek : countsPeriod === "month" ? countsMonth : countsDate;
    const version = ++countsRequestVersion.current;
    try { const data = await api(`/shared-contacts/counts${isAdmin && selected ? `?${countsPeriod}=${selected}` : ""}`); if (version === countsRequestVersion.current) { setCounts(data); setCountsLoadedKey(`${countsPeriod}:${selected}`); setCountsError(false); } }
    catch { if (version === countsRequestVersion.current) { setCounts(null); setCountsError(true); } }
  }, [api, isAdmin, countsDate, countsPeriod, countsWeek, countsMonth]);
  useEffect(() => {
    const timer = window.setTimeout(refreshCounts, 0);
    window.addEventListener("focus", refreshCounts);
    window.addEventListener("crm-leads-updated", refreshCounts);
    return () => { window.clearTimeout(timer); window.removeEventListener("focus", refreshCounts); window.removeEventListener("crm-leads-updated", refreshCounts); };
  }, [refreshCounts]);

  async function changePeriodCounts(person, restore) {
    const value = countsPeriod === "date" ? countsDate : countsPeriod === "week" ? countsWeek : countsMonth;
    if (!value || countsLoadedKey !== `${countsPeriod}:${value}` || periodActionBusy) return;
    const action = restore ? "recuperar los contactos del período" : "poner en cero los contactos del período";
    if (!window.confirm(`¿Querés ${action} para ${person.name}? Los contactos guardados no se borran.`)) return;
    setPeriodActionBusy(true); setPeriodActionMessage("");
    try {
      await api("/shared-contacts/counts/period-reset", { method: restore ? "DELETE" : "POST", body: JSON.stringify({ user_id: person.id, start: counts.period_start, end: counts.period_end }) });
      await refreshCounts(); setPeriodActionMessage(restore ? `Se recuperó el período de ${person.name}.` : `Se puso en cero el período de ${person.name}.`);
    } catch (err) { setPeriodActionMessage(err.message); }
    finally { setPeriodActionBusy(false); }
  }

  async function resetCounter() {
    if (resetBusy || !window.confirm("¿Reiniciar tu contador? Los contactos guardados se conservarán.")) return;
    setResetBusy(true);
    try { await api("/shared-contacts/counts/reset", { method: "POST" }); await refreshCounts(); }
    catch { setCountsError(true); }
    finally { setResetBusy(false); }
  }

  function changeSearch(nextPlatform, nextName) {
    requestVersion.current++;
    setPlatform(nextPlatform); setName(nextName); setResult(null); setError(""); setMessage(""); setChecking(false);
  }
  const lookup = useCallback(async (network, value, version) => {
    if (version !== requestVersion.current) return;
    setChecking(true); setError(""); setResult(null);
    try {
      const params = new URLSearchParams({ platform: network, q: value });
      const data = await api(`/shared-contacts/search?${params}`);
      if (version === requestVersion.current) setResult(data);
    } catch (err) { if (version === requestVersion.current) setError(err.message); }
    finally { if (version === requestVersion.current) setChecking(false); }
  }, [api]);
  useEffect(() => {
    if (name.trim().length < 2 || looksLikeFacebook) return undefined;
    const versionRef = requestVersion;
    const version = ++versionRef.current;
    const timer = window.setTimeout(() => lookup(platform, name, version), 400);
    return () => { window.clearTimeout(timer); if (versionRef.current === version) versionRef.current++; };
  }, [platform, name, lookup, looksLikeFacebook]);
  function search(event) {
    event.preventDefault();
    if (looksLikeFacebook) return;
    setMessage("");
    lookup(platform, name, ++requestVersion.current);
  }
  async function add() {
    if (!result || result.exact || busy) return;
    if (looksLikeInstagram && !window.confirm("Este dato no tiene espacios y podría ser de Instagram. ¿Confirmás que querés guardarlo en Facebook?")) return;
    if (result.similar.length && !window.confirm("Hay contactos parecidos. ¿Revisaste que sea una persona o cuenta diferente?")) return;
    setBusy(true); setError(""); setMessage("");
    try {
      await api("/shared-contacts", { method: "POST", body: JSON.stringify({ platform, name }) });
      setResult(null); setName(""); setMessage("Contacto registrado para todo el equipo.");
      window.dispatchEvent(new Event("crm-leads-updated"));
    } catch (err) { setResult(null); setError(`${err.message} Volvé a buscar para comprobar el estado.`); }
    finally { setBusy(false); }
  }
  function formData() {
    const form = new FormData();
    form.append("file", file); form.append("platform", importPlatform);
    form.append("sheet", sheet); form.append("exclude", exclude);
    return form;
  }
  async function previewImport(event) {
    event.preventDefault();
    if (!file || importBusy) return;
    setImportBusy(true); setImportError(""); setImportResult(null); setPreview(null);
    try {
      const data = await uploadApiFile("/shared-contacts/import/preview", formData());
      setPreview(data); setPreviewPage(0); setSheets(data.sheets || []); setSheet(data.sheet || "");
    } catch (err) { setImportError(err.message); }
    finally { setImportBusy(false); }
  }
  async function importContacts() {
    if (!preview || !file || importBusy) return;
    if (!window.confirm(`Se agregarán hasta ${preview.new_count} contactos como ya contactados para todo el equipo. ¿Continuar?`)) return;
    setImportBusy(true); setImportError("");
    try {
      const data = await uploadApiFile("/shared-contacts/import", formData());
      setImportResult(data); setPreview(null);
      refreshCounts();
    } catch (err) { setImportError(err.message); }
    finally { setImportBusy(false); }
  }
  return <section className="page leads-page">
    <div className="page-intro"><div><h2>Leads compartidos</h2><p>Consultá antes de contactar. Lo que registre una persona del equipo estará disponible para las demás.</p></div></div>
    <section className="leads-card leads-totals" aria-label={isAdmin ? "Contactos registrados por el equipo" : "Tus contactos registrados hoy"}>
      <div><h3>{isAdmin ? "Contactos registrados por el equipo" : "Tu contador de contactos"}</h3><p>{isAdmin ? "Incluye los contactos importados y los agregados por todos." : "Contactos agregados hoy desde el último reinicio, sin importaciones."}</p></div>
      <div className="leads-total"><span>Instagram</span><strong>{counts ? (isAdmin ? counts.totals : counts.today).instagram.toLocaleString("es-AR") : "—"}</strong></div>
      <div className="leads-total"><span>Facebook</span><strong>{counts ? (isAdmin ? counts.totals : counts.today).facebook.toLocaleString("es-AR") : "—"}</strong></div>
      <button type="button" className="secondary small" onClick={refreshCounts}>Actualizar</button>
      {!isAdmin && <button type="button" className="secondary small" disabled={resetBusy} onClick={resetCounter}>Reiniciar contador</button>}
      {countsError && <p className="leads-error" role="alert">No se pudo actualizar el contador. Intentá de nuevo.</p>}
    </section>
    {isAdmin && counts?.today_by_user && <section className="leads-card">
      <h3>Contactos agregados por período</h3>
      <p>Contactos agregados manualmente en el período elegido; no incluye importaciones ni se altera si un vendedor reinicia su contador.</p>
      <div className="lead-followup-filters">
        <label>Ver por<select value={countsPeriod} onChange={(event) => setCountsPeriod(event.target.value)}><option value="date">Día</option><option value="week">Semana</option><option value="month">Mes</option></select></label>
        {countsPeriod === "date" && <label>Fecha<input type="date" value={countsDate} onChange={(event) => setCountsDate(event.target.value)} /></label>}
        {countsPeriod === "week" && <label>Semana<input type="week" value={countsWeek} onChange={(event) => setCountsWeek(event.target.value)} /></label>}
        {countsPeriod === "month" && <label>Mes<input type="month" value={countsMonth} onChange={(event) => setCountsMonth(event.target.value)} /></label>}
      </div>
      {((countsPeriod === "week" && !countsWeek) || (countsPeriod === "month" && !countsMonth)) && <p>Elegí un período para consultar sus totales.</p>}
      {((countsPeriod === "date" && countsDate) || (countsPeriod === "week" && countsWeek) || (countsPeriod === "month" && countsMonth)) &&
      <div className="leads-daily">{counts.today_by_user.map((person) => <div className="leads-daily-row" key={person.id}>
        <strong>{person.name}</strong><span>Instagram: {person.instagram}</span><span>Facebook: {person.facebook}</span><span>Total: {person.instagram + person.facebook}</span><button type="button" className="secondary small" disabled={periodActionBusy || countsLoadedKey !== `${countsPeriod}:${countsPeriod === "date" ? countsDate : countsPeriod === "week" ? countsWeek : countsMonth}`} onClick={() => changePeriodCounts(person, false)}>Poner en cero</button><button type="button" className="secondary small" disabled={periodActionBusy || countsLoadedKey !== `${countsPeriod}:${countsPeriod === "date" ? countsDate : countsPeriod === "week" ? countsWeek : countsMonth}`} onClick={() => changePeriodCounts(person, true)}>Recuperar</button>
      </div>)}</div>}
      {periodActionMessage && <p role="status">{periodActionMessage}</p>}
      <p>Recuperar restaura el mismo período y usuario que pusiste en cero. Si hay otros períodos reiniciados que se superponen, seguirán aplicándose.</p>
    </section>}
    <LeadActivityCalendar api={api} />
    <LeadFollowups api={api} />
    <section className="leads-card">
      <h3>Buscar un contacto</h3>
      <form className="leads-search" onSubmit={search}>
        <label>Red<select value={platform} disabled={busy} onChange={(event) => changeSearch(event.target.value, name)}><option value="instagram">Instagram</option><option value="facebook">Facebook</option></select></label>
        <label>{platform === "instagram" ? "Usuario o enlace de Instagram" : "Nombre y apellido de Facebook"}<input value={name} maxLength={300} disabled={busy} placeholder={platform === "instagram" ? "@usuario" : "Nombre y apellido"} onChange={(event) => changeSearch(platform, event.target.value)} required /></label>
        <button className="primary" disabled={busy || checking || !trimmedName || looksLikeFacebook}><Search size={16} />Buscar</button>
      </form>
      {(looksLikeFacebook || looksLikeInstagram) && <div className="leads-result leads-possible" role="status"><AlertTriangle size={18} /><div>
        <strong>{looksLikeFacebook ? "Parece un nombre de Facebook" : "Parece una cuenta de Instagram"}</strong>
        <p>{looksLikeFacebook ? "Los usuarios de Instagram no llevan espacios. Si es un nombre y apellido, cambiá a Facebook." : "El dato no tiene espacios. Si es una cuenta de Instagram, cambiá de red antes de buscar y guardar."}</p>
        <button type="button" className="secondary small" disabled={busy} onClick={() => changeSearch(looksLikeFacebook ? "facebook" : "instagram", name)}>Cambiar a {looksLikeFacebook ? "Facebook" : "Instagram"}</button>
      </div></div>}
      {checking && <p role="status">Buscando en la lista compartida…</p>}
      {error && <p className="leads-error" role="alert">{error}</p>}
      {message && <p className="leads-success" role="status">{message}</p>}
      {result && (result.exact ? <div className="leads-result leads-match"><AlertTriangle size={18} /><div><strong>Este contacto ya fue registrado</strong><p>{result.exact.name} · {networkLabel[result.exact.platform]}</p></div></div> : <div className={`leads-result ${result.similar.length ? "leads-possible" : "leads-available"}`}>
        {result.similar.length ? <AlertTriangle size={18} /> : <CheckCircle2 size={18} />}
        <div><strong>{result.similar.length ? "Hay contactos parecidos: revisalos antes de continuar" : "No encontramos coincidencias: podés contactarlo"}</strong>
          {result.similar.length > 0 && <ul>{result.similar.map((item) => <li key={item.id}>{item.name}</li>)}</ul>}
          <p>Al agregarlo quedará marcado como contactado para todo el equipo.</p>
          <button type="button" className="primary" disabled={busy} onClick={add}>Agregar como contactado</button>
        </div>
      </div>)}
    </section>
    {isAdmin && <section className="leads-card">
      <details className="leads-collapsible">
      <summary><h3>Importar contactos ya contactados</h3></summary>
      <p>Subí cada archivo por separado y elegí su red. La primera fila debe tener una columna llamada <strong>CUENTA</strong>. Se ignoran las filas vacías y de un solo carácter. Hasta 20.000 filas y 8 MB por archivo; si necesitás más, dividilo en partes.</p>
      <form className="leads-import" onSubmit={previewImport}>
        <label>Red del archivo<select value={importPlatform} disabled={importBusy} onChange={(event) => { setImportPlatform(event.target.value); setPreview(null); setImportResult(null); }}><option value="instagram">Instagram</option><option value="facebook">Facebook</option></select></label>
        <label>Archivo Excel (.xlsx), LibreOffice (.ods) o CSV<input type="file" accept=".xlsx,.ods,.csv" disabled={importBusy} onChange={(event) => { setFile(event.target.files?.[0] || null); setPreview(null); setImportResult(null); setSheet(""); setSheets([]); }} required /></label>
        {sheets.length > 1 && <label>Hoja<select value={sheet} disabled={importBusy} onChange={(event) => { setSheet(event.target.value); setPreview(null); }}>{sheets.map((item) => <option key={item} value={item}>{item}</option>)}</select></label>}
        {file && /\.(xlsx|ods)$/i.test(file.name) && sheets.length === 0 && <label>Nombre de hoja (opcional)<input value={sheet} disabled={importBusy} placeholder="Primera hoja" onChange={(event) => { setSheet(event.target.value); setPreview(null); }} /></label>}
        <label className="leads-exclude">Otros marcadores para ignorar, uno por línea <span>(opcional)</span><textarea rows={2} value={exclude} disabled={importBusy} placeholder="Ej.: relleno" onChange={(event) => { setExclude(event.target.value); setPreview(null); }} /></label>
        <button className="secondary" disabled={!file || importBusy}><Upload size={16} />{importBusy ? "Procesando…" : "Ver vista previa"}</button>
      </form>
      {importError && <p className="leads-error" role="alert">{importError}</p>}
      {preview && <div className="leads-preview"><strong>Vista previa · {networkLabel[importPlatform]}{preview.sheet ? ` · ${preview.sheet}` : ""}</strong>
        <p>{preview.new_count} nuevos · {preview.already_registered} ya registrados · {preview.file_duplicates} repetidos en el archivo · {preview.skipped} filas vacías, de un carácter o excluidas · {preview.invalid_count} inválidas</p>
        {preview.examples.length > 0 && <p>Ejemplos nuevos: {preview.examples.join(", ")}</p>}
        {preview.names.length > 0 && <details><summary>Revisar todos los contactos nuevos</summary><p>{previewPage * 100 + 1}–{Math.min((previewPage + 1) * 100, preview.names.length)} de {preview.names.length}</p><ul className="leads-preview-names">{preview.names.slice(previewPage * 100, (previewPage + 1) * 100).map((value, index) => <li key={`${previewPage}-${index}`}>{value}</li>)}</ul><div className="leads-preview-pages"><button type="button" className="secondary small" disabled={previewPage === 0} onClick={() => setPreviewPage((page) => page - 1)}>Anterior</button><button type="button" className="secondary small" disabled={(previewPage + 1) * 100 >= preview.names.length} onClick={() => setPreviewPage((page) => page + 1)}>Siguiente</button></div></details>}
        {preview.short_count > 0 && <p>Revisá estos nombres cortos ({preview.short_count} en total): {preview.short_examples.join(", ")}. Si alguno es un marcador, agregalo arriba y volvé a generar la vista previa.</p>}
        {preview.invalid_count > 0 && <p>Filas inválidas (se omitirán): {preview.invalid.map((item) => `${item.row}: ${item.value}`).join(" · ")}</p>}
        <p>Los nombres parecidos se guardan por separado; revisá los marcadores antes de importar.</p>
        <button type="button" className="primary" disabled={importBusy || !preview.new_count} onClick={importContacts}>Importar como contactados</button>
      </div>}
      {importResult && <p className="leads-success" role="status">Se importaron {importResult.inserted} contactos. Ya registrados: {importResult.already_registered}. Filas omitidas: {importResult.skipped + importResult.invalid_count + importResult.file_duplicates}.</p>}
      </details>
    </section>}
  </section>;
}
