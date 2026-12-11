import { browserSessionFetch, SessionCoordinationError } from "./session-coordinator";
import { clearAssistantRecoveryForBoard } from "./assistant-command-recovery";
import type {
  BoardEnvelope,
  DcSimulationResult,
  CreateProjectComponentDefinition,
  CreateProjectFootprintDefinition,
  PcbOperation,
  PackageLibrary,
  Project,
  ProjectContents,
  ProjectFile,
  ProjectComponentDefinitionVersion,
  ProjectFootprintDefinitionVersion,
  User,
  UserPreferences,
} from "@/lib/contracts";

export class ClientApiError extends Error {
  constructor(
    message: string,
    public readonly status: number,
    public readonly retryAfter?: string | null,
  ) {
    super(message);
    this.name = "ClientApiError";
  }
}

async function request<T>(path: string, init?: RequestInit) {
  let response: Response;
  try {
    response = await browserSessionFetch(path, init);
  } catch (error) {
    throw new ClientApiError(
      error instanceof SessionCoordinationError ? error.message : "Unable to reach the application. Please check your connection.",
      503,
    );
  }
  const payload = (await response.json().catch(() => ({}))) as {
    error?: string;
  } & T;
  if (!response.ok)
    throw new ClientApiError(
      payload.error ?? "Something went wrong. Please try again.",
      response.status,
      response.headers.get("Retry-After"),
    );
  return payload;
}

export const clientApi = {
  session: async () =>
    (await request<{ user: User }>("/api/auth/session")).user,
  preferences: () => request<UserPreferences>("/api/auth/preferences"),
  updatePreferences: (values: Partial<UserPreferences>) => request<UserPreferences>("/api/auth/preferences", { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(values) }),
  login: (payload: {
    email: string;
    password: string;
    cookie_consent: boolean;
  }) =>
    request<{ user: User }>("/api/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  register: (payload: {
    email: string;
    username: string;
    display_name: string;
    password: string;
    cookie_consent: boolean;
  }) =>
    request<{ user: User }>("/api/auth/register", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  logout: () =>
    request<Record<string, never>>("/api/auth/logout", { method: "POST" }),
  projects: async () =>
    (await request<{ projects: Project[] }>("/api/projects")).projects,
  createProject: async (payload: { name: string; description: string }) =>
    (
      await request<{ project: Project }>("/api/projects", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      })
    ).project,
  createBoard: (
    projectId: string,
    payload: { name: string; width_nm: number; height_nm: number },
  ) =>
    request<BoardEnvelope>(`/api/projects/${projectId}/boards`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...payload, template: "two_layer_rectangular" }),
    }),
  projectContents: (projectId: string) => request<ProjectContents>(`/api/projects/${projectId}/contents`),
  renameBoard: (boardId: string, name: string) => request<{ name: string }>(`/api/boards/${boardId}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name }) }),
  deleteBoard: async (boardId: string) => {
    const result = await request<Record<string, never>>(`/api/boards/${boardId}`, { method: "DELETE" });
    try { clearAssistantRecoveryForBoard(window.sessionStorage, boardId); } catch { /* The server deletion remains authoritative when tab storage is unavailable. */ }
    return result;
  },
  uploadProjectFile: async (projectId: string, file: File) => {
    const intent = await request<{ file: ProjectFile; upload_url: string }>(`/api/projects/${projectId}/files`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ filename: file.name, content_type: file.type || "application/octet-stream", size_bytes: file.size }) });
    const upload = await fetch(intent.upload_url, { method: "PUT", headers: { "Content-Type": intent.file.content_type }, body: file });
    if (!upload.ok) throw new ClientApiError("Storage upload failed. Please try again.", upload.status);
    return request<ProjectFile>(`/api/projects/${projectId}/files/${intent.file.file_id}/complete`, { method: "POST" });
  },
  downloadProjectFile: async (projectId: string, fileId: string) => (await request<{ download_url: string }>(`/api/projects/${projectId}/files/${fileId}/download-url`, { method: "POST" })).download_url,
  deleteProjectFile: (projectId: string, fileId: string) => request<Record<string, never>>(`/api/projects/${projectId}/files/${fileId}`, { method: "DELETE" }),
  componentDefinitions: (projectId: string) =>
    request<ProjectComponentDefinitionVersion[]>(
      `/api/projects/${projectId}/component-definitions`,
    ),
  footprintDefinitions: (projectId: string) =>
    request<ProjectFootprintDefinitionVersion[]>(
      `/api/projects/${projectId}/footprint-definitions`,
    ),
  createComponentDefinition: (
    projectId: string,
    payload: CreateProjectComponentDefinition,
  ) =>
    request<ProjectComponentDefinitionVersion>(
      `/api/projects/${projectId}/component-definitions`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      },
    ),
  createFootprintDefinition: (
    projectId: string,
    payload: CreateProjectFootprintDefinition,
  ) =>
    request<ProjectFootprintDefinitionVersion>(
      `/api/projects/${projectId}/footprint-definitions`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      },
    ),
  board: (boardId: string) => request<BoardEnvelope>(`/api/boards/${boardId}`),
  packageLibrary: (boardId: string) => request<PackageLibrary>(`/api/boards/${boardId}/package-library`),
  commitBoard: (
    boardId: string,
    baseRevisionId: string,
    operations: PcbOperation[],
    clientCommitId: string,
  ) =>
    request<{ revision_id: string; revision: number; board: BoardEnvelope["board"]; connectivity: NonNullable<BoardEnvelope["connectivity"]>; issues: Array<{ human_message: string; category?: string; severity: string; message_code: string; entity_ids?: string[]; location?: [number, number] | null }> }>(
      `/api/boards/${boardId}/commits`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          base_revision_id: baseRevisionId,
          client_commit_id: clientCommitId,
          operations,
        }),
      },
    ),
  previewBoard: (boardId: string, baseRevisionId: string, operations: PcbOperation[]) =>
    request<{ base_revision_id: string; board: BoardEnvelope["board"]; connectivity: NonNullable<BoardEnvelope["connectivity"]>; issues: Array<{ human_message: string; category?: string; severity: string; message_code: string; entity_ids?: string[]; location?: [number, number] | null }> }>(
      `/api/boards/${boardId}/preview`,
      { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ base_revision_id: baseRevisionId, operations }) },
    ),
  validateBoard: (boardId: string) =>
    request<{ validation_run_id: string; status: string; revision: number }>(
      `/api/boards/${boardId}/validation`,
      { method: "POST" },
    ),
  validationRun: (runId: string) =>
    request<{
      violations: Array<{
        human_message: string;
        severity: string;
        message_code: string;
        entity_ids?: string[];
        location?: [number, number] | null;
      }>;
    }>(`/api/validation-runs/${runId}`),
  simulateDc: (boardId: string) =>
    request<DcSimulationResult>(`/api/boards/${boardId}/simulate/dc`, {
      method: "POST",
    }),
  importKicad: async (projectId: string, file: File) => {
    let response: Response;
    try {
      response = await fetch(
        `/api/projects/${encodeURIComponent(projectId)}/imports`,
        {
          method: "POST",
          credentials: "same-origin",
          headers: { "X-Source-Filename": file.name },
          body: file,
        },
      );
    } catch {
      throw new ClientApiError(
        "Unable to reach the application. Please check your connection.",
        503,
      );
    }
    const payload = (await response.json().catch(() => ({}))) as {
      error?: string;
      board_id?: string;
    };
    if (!response.ok || !payload.board_id)
      throw new ClientApiError(
        payload.error ?? "Unable to import this board.",
        response.status,
      );
    return payload.board_id;
  },
};
