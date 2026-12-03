"use client";

import { ChangeEvent, FormEvent, useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ArrowUpRightIcon, CloseIcon, PlusIcon } from "@/components/icons";
import { WorkspaceDialog } from "@/components/workspace-dialog";
import { Brand } from "@/components/brand";
import { ThemeToggle } from "@/components/theme-provider";
import { clientApi, ClientApiError } from "@/lib/client-api";
import type { ProjectContents as ProjectContentsData, ProjectFile } from "@/lib/contracts";

const ACCEPTED_TYPES = "application/pdf,application/json,text/plain,text/csv,image/jpeg,image/png,image/webp,.docx,.xlsx,.pptx";
const fileSize = (bytes: number) => bytes < 1024 * 1024 ? `${Math.ceil(bytes / 1024)} KB` : `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
const formatDate = (date: string) => new Intl.DateTimeFormat("en", { month: "short", day: "numeric", year: "numeric" }).format(new Date(date));

function ProjectHeader() {
  return (
    <header className="contents-header">
      <Link href="/" aria-label="Daedulus projects"><Brand /></Link>
      <div className="contents-header-actions"><Link className="contents-back" href="/">Projects</Link><ThemeToggle /></div>
    </header>
  );
}

function ProjectLoadingSection({ title }: { title: "Boards" | "Files" }) {
  return (
    <section className="contents-section">
      <div className="contents-heading">
        <h2>{title}</h2>
        <div className="contents-actions">
          {title === "Boards" ? <span className="project-loading-block project-loading-action" /> : null}
          <span className="project-loading-block project-loading-action" />
        </div>
      </div>
      <div className="board-list project-loading-list">
        <div className="content-row">
          <div className="project-loading-labels">
            <span className="project-loading-block" />
            <span className="project-loading-block" />
          </div>
        </div>
      </div>
    </section>
  );
}

function ProjectLoading() {
  return (
    <>
      <p className="sr-only" role="status">Loading project…</p>
      <div className="project-loading-body" aria-hidden="true">
        <div className="contents-hero project-loading-labels">
          <span className="project-loading-block project-loading-title" />
          <span className="project-loading-block" />
        </div>
        <ProjectLoadingSection title="Boards" />
        <ProjectLoadingSection title="Files" />
      </div>
    </>
  );
}

export function ProjectContents({ projectId }: { projectId: string }) {
  const router = useRouter(); const fileInput = useRef<HTMLInputElement>(null);
  const [contents, setContents] = useState<ProjectContentsData | null>(null); const [error, setError] = useState(""); const [busy, setBusy] = useState(""); const [renameTarget, setRenameTarget] = useState<{ id: string; name: string } | null>(null);
  const refresh = useCallback(async () => { try { setContents(await clientApi.projectContents(projectId)); } catch (cause) { if (cause instanceof ClientApiError && cause.status === 401) router.replace("/auth"); else setError(cause instanceof Error ? cause.message : "Unable to load this project."); } }, [projectId, router]);
  useEffect(() => { const timer = window.setTimeout(() => { void refresh(); }, 0); return () => window.clearTimeout(timer); }, [refresh]);
  async function upload(event: ChangeEvent<HTMLInputElement>) { const file = event.target.files?.[0]; if (!file) return; setBusy("upload"); setError(""); try { await clientApi.uploadProjectFile(projectId, file); await refresh(); } catch (cause) { setError(cause instanceof Error ? cause.message : "Unable to upload file."); } finally { setBusy(""); event.target.value = ""; } }
  async function removeBoard(id: string) { if (!window.confirm("Delete this board and all of its saved revisions?")) return; setBusy(id); try { await clientApi.deleteBoard(id); await refresh(); } catch (cause) { setError(cause instanceof Error ? cause.message : "Unable to delete board."); } finally { setBusy(""); } }
  async function removeFile(id: string) { if (!window.confirm("Remove this file from the project?")) return; setBusy(id); try { await clientApi.deleteProjectFile(projectId, id); setContents((value) => value ? { ...value, files: value.files.filter((file) => file.file_id !== id) } : value); } catch (cause) { setError(cause instanceof Error ? cause.message : "Unable to remove file."); } finally { setBusy(""); } }
  async function download(file: ProjectFile) { setBusy(file.file_id); try { window.location.assign(await clientApi.downloadProjectFile(projectId, file.file_id)); } catch (cause) { setError(cause instanceof Error ? cause.message : "Unable to prepare download."); } finally { setBusy(""); } }
  if (!contents && !error) {
    return <main className="project-contents" aria-label="Loading project"><ProjectHeader /><ProjectLoading /></main>;
  }

  if (!contents) {
    return <main className="screen-loading"><div className="load-error">
      <h1>Project unavailable</h1>
      <p role="alert">{error}</p>
      <div className="button-group">
        <Link className="button button-secondary" href="/">Projects</Link>
        <button className="button button-primary" type="button" onClick={() => { setError(""); void refresh(); }}>Try again</button>
      </div>
    </div></main>;
  }

  return (
    <main className="project-contents">
      <ProjectHeader />
      <section className="contents-hero">
        <h1>{contents.project.name}</h1>
        {contents.project.description ? <p>{contents.project.description}</p> : null}
      </section>
      {error ? <p className="contents-error" role="alert">{error}</p> : null}
      <section className="contents-section">
        <div className="contents-heading">
          <h2>Boards</h2>
          <div className="contents-actions">
            <Link className="button button-secondary" href={`/projects/${projectId}/imports/kicad`}>Import KiCad</Link>
            <Link className="button button-primary" href={`/projects/${projectId}/boards/new`}><PlusIcon />New board</Link>
          </div>
        </div>
        {contents.boards.length ? <div className="board-list">{contents.boards.map(board => (
          <article className="content-row" key={board.board_id}>
            <div className="content-row-main">
              <span className={`archive-dot is-${board.archive_status}`} aria-hidden="true" />
              <div>
                <h3>{board.name}</h3>
                <p>Revision {board.current_revision} · {formatDate(board.updated_at)} · {board.archive_status === "archived" ? "Archived" : "Archive syncing"}</p>
              </div>
            </div>
            <div className="row-actions">
              <Link className="button button-secondary" href={`/projects/${projectId}/boards/${board.board_id}`}>Open <ArrowUpRightIcon /></Link>
              <button className="text-button" type="button" onClick={() => setRenameTarget({ id: board.board_id, name: board.name })}>Rename</button>
              <button className="text-button text-danger" type="button" disabled={busy === board.board_id} onClick={() => void removeBoard(board.board_id)}>Delete</button>
            </div>
          </article>
        ))}</div> : <p className="contents-empty">No boards yet</p>}
      </section>
      <section className="contents-section">
        <div className="contents-heading">
          <h2>Files</h2>
          <div>
            <input ref={fileInput} hidden type="file" accept={ACCEPTED_TYPES} onChange={upload} />
            <button className="button button-secondary" type="button" disabled={busy === "upload"} onClick={() => fileInput.current?.click()}>{busy === "upload" ? "Uploading…" : "Upload file"}</button>
          </div>
        </div>
        {contents.files.length ? <div className="board-list">{contents.files.map(file => (
          <article className="content-row" key={file.file_id}>
            <div className="content-row-main">
              <span className="file-mark" aria-hidden="true"><ArrowUpRightIcon /></span>
              <div>
                <h3>{file.original_filename}</h3>
                <p>{fileSize(file.size_bytes)} · Uploaded {formatDate(file.uploaded_at ?? file.created_at)}</p>
              </div>
            </div>
            <div className="row-actions">
              <button className="text-button" type="button" disabled={busy === file.file_id} onClick={() => void download(file)}>Download</button>
              <button className="text-button text-danger" type="button" disabled={busy === file.file_id} onClick={() => void removeFile(file.file_id)}>Delete</button>
            </div>
          </article>
        ))}</div> : <p className="contents-empty">No files yet</p>}
      </section>
      {renameTarget ? <RenameDialog target={renameTarget} onClose={() => setRenameTarget(null)} onSubmit={async name => { await clientApi.renameBoard(renameTarget.id, name); setRenameTarget(null); await refresh(); }} /> : null}
    </main>
  );
}

function RenameDialog({ target, onClose, onSubmit }: { target: { id: string; name: string }; onClose: () => void; onSubmit: (name: string) => Promise<void> }) { const [name, setName] = useState(target.name); const [error, setError] = useState(""); const [saving, setSaving] = useState(false); async function submit(event: FormEvent) { event.preventDefault(); if (saving) return; setError(""); if (!name.trim()) { setError("Enter a board name."); return; } setSaving(true); try { await onSubmit(name); } catch (cause) { setError(cause instanceof Error ? cause.message : "Unable to rename board."); } finally { setSaving(false); } } return <WorkspaceDialog labelledBy="rename-board-title" busy={saving} onDismiss={onClose}><form className="rename-dialog" onSubmit={submit}><div className="create-panel-heading"><h2 id="rename-board-title">Rename board</h2><button className="icon-button" type="button" onClick={onClose} aria-label="Close" disabled={saving}><CloseIcon /></button></div><label className="field"><span>Board name</span><input data-dialog-focus value={name} maxLength={160} onChange={(event) => setName(event.target.value)} required /></label>{error ? <p role="alert" className="form-error">{error}</p> : null}<div className="dialog-actions"><button className="button button-secondary" type="button" disabled={saving} onClick={onClose}>Cancel</button><button className="button button-primary" disabled={saving}>{saving ? "Saving…" : "Save name"}</button></div></form></WorkspaceDialog>; }
