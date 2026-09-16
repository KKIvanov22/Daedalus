"use client";
import { ChangeEvent, useState } from "react";
import { useRouter } from "next/navigation";
import { clientApi, ClientApiError } from "@/lib/client-api";
const MAX_BYTES = 25 * 1024 * 1024;
export function KicadImport({ projectId }: { projectId: string }) {
  const router = useRouter(); const [file, setFile] = useState<File | null>(null); const [error, setError] = useState(""); const [loading, setLoading] = useState(false);
  function choose(event: ChangeEvent<HTMLInputElement>) { const candidate = event.target.files?.[0] ?? null; if (!candidate) return; if (!candidate.name.toLowerCase().endsWith(".kicad_pcb") || candidate.size === 0 || candidate.size > MAX_BYTES) { setFile(null); setError("Choose a non-empty .kicad_pcb file no larger than 25 MiB."); return; } setFile(candidate); setError(""); }
  async function submit() { if (!file) return; setLoading(true); setError(""); try { const boardId = await clientApi.importKicad(projectId, file); router.replace(`/projects/${projectId}/boards/${boardId}`); } catch (cause) { setError(cause instanceof ClientApiError ? cause.message : "Unable to import this board."); } finally { setLoading(false); } }
  return <main className="pcb-setup"><section className="pcb-setup-card"><p className="eyebrow">KiCad board import</p><h1>Bring a board into Daedalus.</h1><p>KiCad `.kicad_pcb` files are parsed as untrusted data. The import is bounded to 25 MiB and reports unsupported fidelity on completion.</p><label className="field"><span>KiCad board file</span><input type="file" accept=".kicad_pcb" onChange={choose} /></label><p className="form-status" aria-live="polite">{error ? <span className="form-error">{error}</span> : file ? `${file.name} · ${(file.size / 1024).toFixed(1)} KiB` : ""}</p><button className="button button-primary" type="button" disabled={!file || loading} onClick={() => void submit()}>{loading ? "Importing…" : "Import board"}</button></section></main>;
}
