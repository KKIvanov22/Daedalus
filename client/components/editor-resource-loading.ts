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

export const SAVE_PREFERENCE_WARNING = "Account save preference could not be confirmed. Autosave is off; use Save to commit your edits.";
export const EDITOR_DEFAULT_WARNING = "Account editor defaults could not be confirmed. Using a 0.1 mm grid and 45° routing for this session.";

export function confirmedSaveMode(preferences: UserPreferences): UserPreferences["save_mode"] | null {
  return preferences.save_mode === "auto" || preferences.save_mode === "manual" ? preferences.save_mode : null;
}

export function withSavePreferenceWarning(warnings: string[], showWarning: boolean): string[] {
  const otherWarnings = warnings.filter(warning => warning !== SAVE_PREFERENCE_WARNING);
  return showWarning ? [...otherWarnings, SAVE_PREFERENCE_WARNING] : otherWarnings;
}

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
  const confirmed = preferences.status === "fulfilled" ? confirmedSaveMode(preferences.value) : null;
  const saveMode = confirmed ?? "manual";
  if (!confirmed) warnings.push(SAVE_PREFERENCE_WARNING);
  const value = preferences.status === "fulfilled" ? preferences.value : null;
  const gridNm = value && Number.isSafeInteger(value.grid_nm) && value.grid_nm >= 1_000 && value.grid_nm <= 10_000_000 ? value.grid_nm : 100_000;
  const routeAngle = value?.route_angle === "45" || value?.route_angle === "90" ? value.route_angle : "45";
  if (!value || gridNm !== value.grid_nm || routeAngle !== value.route_angle) warnings.push(EDITOR_DEFAULT_WARNING);
  return {
    board: board.value,
    components: components.status === "fulfilled" ? components.value : [],
    footprints: footprints.status === "fulfilled" ? footprints.value : [],
    saveMode,
    gridNm,
    routeAngle,
    warnings,
  };
}
