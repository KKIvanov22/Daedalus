"use client";

import { FormEvent, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { Brand } from "@/components/brand";
import { ArrowUpRightIcon, CloseIcon, LogoutIcon, MoonIcon, PlusIcon, SunIcon } from "@/components/icons";
import { clientApi, ClientApiError } from "@/lib/client-api";
import type { Project, User } from "@/lib/contracts";

type DashboardState = "loading" | "ready" | "error";

export function ProjectDashboard() {
  const router = useRouter();
  const [state, setState] = useState<DashboardState>("loading");
  const [user, setUser] = useState<User | null>(null);
  const [projects, setProjects] = useState<Project[]>([]);
  const [error, setError] = useState("");
  const [isPanelOpen, setIsPanelOpen] = useState(false);
  const [isLoggingOut, setIsLoggingOut] = useState(false);
  const [isDark, setIsDark] = useState(false);

  async function fetchWorkspace() {
    try {
      const [nextUser, nextProjects] = await Promise.all([clientApi.session(), clientApi.projects()]);
      setUser(nextUser); setProjects(nextProjects); setState("ready");
    } catch (loadError) {
      if (loadError instanceof ClientApiError && loadError.status === 401) { router.replace("/auth"); return; }
      setError(loadError instanceof Error ? loadError.message : "Unable to load your workspace."); setState("error");
    }
  }

  useEffect(() => {
    let active = true;
    async function initialize() {
      try {
        const [nextUser, nextProjects] = await Promise.all([clientApi.session(), clientApi.projects()]);
        if (!active) return;
        setUser(nextUser); setProjects(nextProjects); setState("ready");
      } catch (loadError) {
        if (!active) return;
        if (loadError instanceof ClientApiError && loadError.status === 401) { router.replace("/auth"); return; }
        setError(loadError instanceof Error ? loadError.message : "Unable to load your workspace."); setState("error");
      }
    }
    void initialize();
    return () => { active = false; };
  }, [router]);

  async function logout() { setIsLoggingOut(true); try { await clientApi.logout(); } finally { router.replace("/auth"); router.refresh(); } }
  function addProject(project: Project) { setProjects((current) => [project, ...current]); setIsPanelOpen(false); }

  if (state === "loading") return <DashboardLoading />;
  if (state === "error") return <main className="screen-loading"><div className="load-error"><p className="eyebrow">Workspace unavailable</p><h1>We could not load your projects.</h1><p>{error}</p><button className="button button-primary" onClick={() => { setState("loading"); void fetchWorkspace(); }}>Try again <ArrowUpRightIcon /></button></div></main>;

  return <main className="dashboard-page" data-theme={isDark ? "dark" : "light"}>
    <header className="dashboard-header"><Brand /><div className="header-actions"><span className="user-name">{user?.display_name}</span><button className="icon-button" type="button" aria-label={isDark ? "Use light theme" : "Use dark theme"} onClick={() => setIsDark((current) => !current)}>{isDark ? <SunIcon /> : <MoonIcon />}</button><button className="icon-button" type="button" aria-label="Sign out" onClick={() => void logout()} disabled={isLoggingOut}><LogoutIcon /></button></div></header>
    <section className="dashboard-hero" aria-labelledby="workspace-title"><p className="eyebrow">Your workspace</p><div className="hero-row"><h1 id="workspace-title">Move work forward<br />with more clarity.</h1><p>Keep the work that matters visible, then make its next step feel possible.</p></div></section>
    <section className="projects-section" aria-labelledby="projects-title"><div className="section-heading"><div><p className="eyebrow">{projects.length === 1 ? "1 project" : `${projects.length} projects`}</p><h2 id="projects-title">In progress</h2></div><button className="button button-primary" type="button" onClick={() => setIsPanelOpen(true)} aria-expanded={isPanelOpen} aria-controls="create-project"><PlusIcon />New project</button></div>
      {projects.length > 0 ? <div className="project-grid">{projects.map((project, index) => <ProjectCard key={project.project_id} project={project} index={index} />)}</div> : <EmptyProjects onCreate={() => setIsPanelOpen(true)} />}
    </section>
    {isPanelOpen && <ProjectForm onClose={() => setIsPanelOpen(false)} onCreated={addProject} />}
  </main>;
}

function ProjectForm({ onClose, onCreated }: { onClose: () => void; onCreated: (project: Project) => void }) {
  const [name, setName] = useState(""); const [description, setDescription] = useState(""); const [error, setError] = useState(""); const [isSubmitting, setIsSubmitting] = useState(false);
  async function submit(event: FormEvent<HTMLFormElement>) { event.preventDefault(); setError(""); setIsSubmitting(true); try { onCreated(await clientApi.createProject({ name, description })); } catch (creationError) { setError(creationError instanceof ClientApiError ? creationError.message : "Unable to create the project."); } finally { setIsSubmitting(false); } }
  return <div className="dialog-backdrop" role="presentation" onMouseDown={onClose}><section id="create-project" className="dialog create-dialog" role="dialog" aria-modal="true" aria-labelledby="create-title" onMouseDown={(event) => event.stopPropagation()}><div className="create-panel-heading"><div><p className="eyebrow">New project</p><h3 id="create-title">Give the work a clear home.</h3></div><button className="icon-button" type="button" onClick={onClose} aria-label="Close new project form"><CloseIcon /></button></div><form className="project-form" onSubmit={submit}><label className="field"><span>Project name</span><input value={name} onChange={(event) => setName(event.target.value)} maxLength={200} required autoFocus /></label><label className="field"><span>Context <em>Optional</em></span><textarea value={description} onChange={(event) => setDescription(event.target.value)} maxLength={10000} rows={4} /></label><div className="project-form-footer"><div className="form-status" aria-live="polite">{error && <p className="form-error">{error}</p>}</div><div className="button-group"><button className="button button-secondary" type="button" onClick={onClose}>Cancel</button><button className="button button-primary" type="submit" disabled={isSubmitting}>{isSubmitting ? "Creating..." : "Create project"}<ArrowUpRightIcon /></button></div></div></form></section></div>;
}

function ProjectCard({ project, index }: { project: Project; index: number }) {
  const created = new Intl.DateTimeFormat("en", { month: "short", day: "numeric", year: "numeric" }).format(new Date(project.created_at));
  return <article className="project-card" style={{ "--card-index": index } as React.CSSProperties}><div className="project-card-mark" aria-hidden="true">{String(index + 1).padStart(2, "0")}</div><div><p className="project-date">Created {created}</p><h3>{project.name}</h3><p className="project-description">{project.description || "A blank canvas for what comes next."}</p></div><div className="project-card-links"><Link href={`/projects/${project.project_id}`}>Open project <ArrowUpRightIcon /></Link><Link href={`/projects/${project.project_id}/boards/new`}>New board</Link></div></article>;
}

function EmptyProjects({ onCreate }: { onCreate: () => void }) { return <div className="empty-projects"><div className="empty-orbit" aria-hidden="true"><span /><span /></div><p className="eyebrow">Nothing here yet</p><h3>Every project starts<br />with a first move.</h3><p>Give the first one a name. You can shape the rest as you go.</p><button className="button button-secondary" type="button" onClick={onCreate}><PlusIcon />Start a project</button></div>; }
function DashboardLoading() { return <main className="dashboard-page" aria-busy="true" aria-label="Loading workspace"><header className="dashboard-header"><Brand /></header><section className="dashboard-hero skeleton-copy"><span /><span /><span /></section><section className="projects-section"><div className="skeleton-heading" /><div className="project-grid">{[0, 1, 2].map((item) => <div key={item} className="project-card skeleton-card" />)}</div></section></main>; }
