import type {
  BoardEnvelope,
  ProjectComponentDefinitionVersion,
  ProjectFootprintDefinitionVersion,
  UserPreferences,
} from "../lib/contracts";

type Requests = {
  board: Promise<BoardEnvelope>;
  components: Promise<ProjectComponentDefinitionVersion[]>;
  footprints: Promise<ProjectFootprintDefinitionVersion[]>;
  preferences: Promise<UserPreferences>;
};

function requireAuthentication(reason: unknown): void {
  if (reason && typeof reason === "object" && "status" in reason && reason.status === 401) throw reason;
}

/** Only the canonical board is required to edit; unavailable account preferences must never trigger unrequested autosave. */
export async function loadEditorResources(requests: Requests) {
  const [board, components, footprints, preferences] = await Promise.allSettled([
    requests.board,
    requests.components,
    requests.footprints,
    requests.preferences,
  ]);
  if (board.status === "rejected") throw board.reason;
  for (const resource of [components, footprints, preferences]) {
    if (resource.status === "rejected") requireAuthentication(resource.reason);
  }

  const warnings: string[] = [];
  if (components.status === "rejected" || footprints.status === "rejected") {
    warnings.push("Project library is temporarily unavailable. Existing board content remains editable, but library placement is disabled.");
  }
  const saveMode = preferences.status === "fulfilled" &&
    (preferences.value.save_mode === "auto" || preferences.value.save_mode === "manual")
    ? preferences.value.save_mode
    : "manual";
  if (preferences.status === "rejected" || saveMode !== preferences.value.save_mode) {
    warnings.push("Account save preference could not be confirmed. Autosave is off; use Save to commit your edits.");
  }
  return {
    board: board.value,
    components: components.status === "fulfilled" ? components.value : [],
    footprints: footprints.status === "fulfilled" ? footprints.value : [],
    saveMode,
    warnings,
  };
}
