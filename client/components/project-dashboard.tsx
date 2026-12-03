"use client";

import { FormEvent, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { WorkspaceDialog } from "@/components/workspace-dialog";
import { CircuitConnection } from "@/components/circuit-connection";
import { Brand } from "@/components/brand";
import { ArrowUpRightIcon, CloseIcon, LogoutIcon, PlusIcon } from "@/components/icons";
import { ThemeToggle } from "@/components/theme-provider";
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
  if (state === "error") return <main className="screen-loading"><div className="load-error"><h1>We could not load your projects.</h1><p>{error}</p><button className="button button-primary" onClick={() => { setState("loading"); void fetchWorkspace(); }}>Try again <ArrowUpRightIcon /></button></div></main>;

  return <main className="dashboard-page">
    <header className="dashboard-header"><Brand /><div className="header-actions"><span className="user-name">{user?.display_name}</span><Link className="contents-back" href="/settings">Settings</Link><ThemeToggle /><button className="icon-button" type="button" aria-label="Sign out" onClick={() => void logout()} disabled={isLoggingOut}><LogoutIcon /></button></div></header>
    <section className="projects-section" aria-labelledby="projects-title">
      <div className="project-masthead">
        <div className="section-heading">
          <div className="project-masthead-copy">
            <h1 id="projects-title">Projects</h1>
            <p>{projects.length === 0 ? "Create your first project" : `${projects.length} ${projects.length === 1 ? "project" : "projects"} in your workspace`}</p>
          </div>
          <CircuitConnection />
          <button className="button button-primary" type="button" onClick={() => setIsPanelOpen(true)} aria-expanded={isPanelOpen} aria-controls={isPanelOpen ? "create-project" : undefined}><PlusIcon />New project</button>
        </div>
      </div>
      {projects.length > 0 ? <ul className="project-grid">{projects.map(project => <ProjectCard key={project.project_id} project={project} />)}</ul> : <p className="empty-projects">No projects yet</p>}
    </section>
    {isPanelOpen && <ProjectForm onClose={() => setIsPanelOpen(false)} onCreated={addProject} />}
  </main>;
}

function ProjectForm({ onClose, onCreated }: { onClose: () => void; onCreated: (project: Project) => void }) {
  const [name, setName] = useState(""); const [description, setDescription] = useState(""); const [error, setError] = useState(""); const [isSubmitting, setIsSubmitting] = useState(false);
  async function submit(event: FormEvent<HTMLFormElement>) { event.preventDefault(); if (isSubmitting) return; setError(""); if (!name.trim()) { setError("Enter a project name."); return; } setIsSubmitting(true); try { onCreated(await clientApi.createProject({ name, description })); } catch (creationError) { setError(creationError instanceof ClientApiError ? creationError.message : "Unable to create the project."); } finally { setIsSubmitting(false); } }
  return <WorkspaceDialog id="create-project" labelledBy="create-title" busy={isSubmitting} onDismiss={onClose}><div className="create-panel-heading"><h2 id="create-title">New project</h2><button className="icon-button" type="button" onClick={onClose} aria-label="Close new project form" disabled={isSubmitting}><CloseIcon /></button></div><form className="project-form" onSubmit={submit}><label className="field"><span>Project name</span><input value={name} onChange={(event) => setName(event.target.value)} maxLength={200} required data-dialog-focus /></label><label className="field"><span>Description <em>Optional</em></span><textarea value={description} onChange={(event) => setDescription(event.target.value)} maxLength={10000} rows={4} /></label><div className="project-form-footer"><div className="form-status" aria-live="polite">{error && <p className="form-error">{error}</p>}</div><div className="button-group"><button className="button button-secondary" type="button" disabled={isSubmitting} onClick={onClose}>Cancel</button><button className="button button-primary" type="submit" disabled={isSubmitting}>{isSubmitting ? "Creating..." : "Create project"}<ArrowUpRightIcon /></button></div></div></form></WorkspaceDialog>;
}

const projectDate = new Intl.DateTimeFormat("en", { month: "short", day: "numeric", year: "numeric" });

function ProjectCard({ project }: { project: Project }) {
  const created = new Date(project.created_at);
  return (
    <li>
      <Link className="project-card" href={`/projects/${project.project_id}`}>
        <span className="project-summary">
          <strong>{project.name}</strong>
          {project.description ? <span className="project-description">{project.description}</span> : null}
        </span>
        <span className="project-date">Created <time dateTime={project.created_at}>{projectDate.format(created)}</time></span>
        <span className="project-card-action">Open project <ArrowUpRightIcon /></span>
      </Link>
    </li>
  );
}

function DashboardLoading() {
  return (
    <main className="dashboard-page" aria-busy="true" aria-label="Loading workspace">
      <header className="dashboard-header"><Brand /></header>
      <section className="projects-section">
        <div className="project-masthead"><div className="section-heading"><h1>Projects</h1></div></div>
        <div className="project-grid" aria-hidden="true">
          {[0, 1, 2].map(item => <div key={item} className="project-skeleton"><span /></div>)}
        </div>
      </section>
    </main>
  );
}
