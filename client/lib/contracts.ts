export type User = {
  user_id: string;
  email: string;
  username: string;
  display_name: string;
  created_at: string;
};

export type UserPreferences = {
  theme: "light" | "dark" | null;
  save_mode: "auto" | "manual";
  grid_nm: number;
  route_angle: "45" | "90";
};

export type Project = {
  project_id: string;
  owner_user_id: string;
  name: string;
  description: string;
  created_at: string;
};

export type TokenResponse = {
  access_token: string;
  refresh_token: string;
  token_type: "bearer";
  access_token_expires_in: number;
  user: User;
};

export type AuthMode = "login" | "register";

export type PointNm = { x: number; y: number };
export type PackageModel = {
  id: string; version: number; uri: string; sha256: string; format?: "glb";
  translation_mm?: [number, number, number]; rotation_deg?: [number, number, number]; scale?: [number, number, number];
  source_url?: string | null; source_type?: string; license?: string | null; attribution?: string | null;
};
export type FootprintPad = {
  id: string; number: string; terminal_number?: string | null; local_position: PointNm;
  size_x_nm: number; size_y_nm: number; drill_nm?: number | null; copper_layer_ids?: string[];
  shape?: "circle" | "rect" | "oval" | "roundrect" | "custom"; rotation_degrees?: number;
  plated?: boolean; mask_expansion_nm?: number | null; paste_enabled?: boolean; roundrect_ratio?: number; custom_outline?: PointNm[];
};
export type FootprintGraphic = {
  kind: string; layer: string; points: PointNm[]; text?: string | null; radius_nm?: number | null;
  stroke_width_nm?: number; rotation_degrees?: number; text_size_nm?: number; hidden?: boolean;
};
export type PackageFootprint = {
  id: string; name: string; version?: number; display_name?: string | null; body_outline?: BoardPolygon | null; courtyard?: BoardPolygon | null;
  pads?: FootprintPad[]; graphics?: FootprintGraphic[]; models?: PackageModel[];
  source_url?: string | null; source_type?: string; license?: string | null; attribution?: string | null;
};
export type BoardLayer = {
  id: string;
  order: number;
  name: string;
  kind: string;
  enabled: boolean;
  thickness_nm?: number | null;
  material?: string | null;
  copper_thickness_nm?: number | null;
  dielectric_constant?: number | null;
};
export type BoardNet = {
  id: string;
  name: string;
  terminal_ids: string[];
  class_id?: string | null;
};
export type BoardNetClass = {
  id: string;
  name: string;
  track_width_nm: number;
  clearance_nm: number;
  via_diameter_nm: number;
  via_drill_nm: number;
};
export type BoardTrack = {
  id: string;
  net_id: string;
  layer_id: string;
  width_nm: number;
  segments: Array<{ start: PointNm; end: PointNm }>;
};
export type BoardPolygon = { vertices: PointNm[] };
export type BoardKeepout = { id: string; layer_ids: string[]; geometry: BoardPolygon };
export type BoardZone = {
  id: string;
  net_id: string | null;
  layer_ids: string[];
  outline: BoardPolygon;
  holes: BoardPolygon[];
  clearance_nm: number;
  min_thickness_nm: number;
  priority: number;
  keepout: boolean;
};
export type BoardGraphic = {
  id: string;
  layer_id: string;
  kind: "line" | "polygon";
  points: PointNm[];
  stroke_width_nm: number;
};
export type BoardDesignConstraints = {
  min_trace_width_nm: number;
  min_clearance_nm: number;
  min_via_diameter_nm: number;
  min_drill_nm: number;
  min_annular_ring_nm: number;
  hole_to_hole_clearance_nm: number;
  copper_to_edge_nm: number;
};
export type CanonicalBoard = {
  id: string;
  thickness_nm?: number | null;
  name: string;
  schema_version: number;
  revision: number;
  constraints: BoardDesignConstraints;
  outline: BoardPolygon;
  cutouts?: BoardPolygon[];
  keepouts?: BoardKeepout[];
  zones?: BoardZone[];
  graphics?: BoardGraphic[];
  layers: BoardLayer[];
  nets: BoardNet[];
  net_classes?: BoardNetClass[];
  terminals: Array<{
    id: string;
    component_id: string;
    pin_id: string;
    pad_id: string;
    net_id: string | null;
    position: PointNm;
    radius_nm: number;
    layer_ids: string[];
  }>;
  traces: BoardTrack[];
  vias: Array<{
    id: string;
    net_id: string;
    position: PointNm;
    diameter_nm: number;
    drill_nm?: number;
    start_layer_id?: string;
    end_layer_id?: string;
    via_type?: string;
    plated?: boolean;
  }>;
  components: Array<{
    id: string;
    definition_id: string;
    footprint_id: string;
    reference: string;
    position: PointNm;
    rotation_degrees: number;
    side: string;
    fitted?: boolean;
    locked: boolean;
    value: string;
    properties: Record<string, string>;
    definition_version?: number | null;
    footprint_version?: number | null;
  }>;
  component_definitions: Array<{
    id: string;
    generic_type: string;
    name?: string;
    manufacturer?: string | null;
    mpn?: string | null;
    category?: string;
    reference_prefix?: string;
    default_value?: string;
    version?: number;
    family?: string | null;
    model?: string | null;
    description?: string | null;
    datasheet_url?: string | null;
    product_url?: string | null;
    asset_3d?: PackageModel | null;
    pins?: Array<{ id: string; number: string; name: string; required?: boolean; pad_number?: string | null; aliases?: string[]; capabilities?: string[]; electrical_type?: string; notes?: string | null }>;
  }>;
  footprint_definitions: PackageFootprint[];
};
export type BoardEnvelope = {
  board_id: string;
  name: string;
  archive_status: "pending" | "retrying" | "archived";
  revision_id: string;
  revision: number;
  board: CanonicalBoard;
  connectivity?: {
    islands: string[][];
    zone_fills?: Array<{
      id: string;
      zone_id: string;
      net_id: string;
      layer_id: string;
      outline: PointNm[];
      holes: PointNm[][];
    }>;
  };
  import_report?: {
    source_format: string;
    fidelity_warnings: string[];
    components_imported: number;
    nets_imported: number;
    traces_imported: number;
    vias_imported: number;
    features?: Array<{
      name: string;
      status: "supported" | "partially_supported" | "unsupported" | "lossy";
      detail: string;
    }>;
  };
};
export type SimulationDiagnostic = {
  severity: "error" | "warning" | "info";
  code: string;
  message: string;
  entity_ids: string[];
};
export type DcSimulationResult = {
  revision_id: string;
  revision: number;
  status: "completed" | "blocked" | "failed";
  reference_net_id: string | null;
  diagnostics: SimulationDiagnostic[];
  nodes: Array<{ net_id: string; voltage_v: number }>;
  branches: Array<{
    component_id: string;
    reference: string;
    model: string;
    positive_net_id: string;
    negative_net_id: string;
    current_a: number;
    power_w: number;
  }>;
};
export type ProjectBoard = {
  board_id: string;
  name: string;
  current_revision: number;
  archive_status: "pending" | "retrying" | "archived";
  created_at: string;
  updated_at: string;
};
export type ProjectFile = {
  file_id: string;
  original_filename: string;
  content_type: string;
  size_bytes: number;
  created_at: string;
  uploaded_at: string | null;
};
export type ProjectContents = { project: Project; boards: ProjectBoard[]; files: ProjectFile[] };
export type ProjectComponentDefinitionVersion = {
  component_definition_id: string;
  component_definition_version_id: string;
  name: string;
  version: number;
  payload: {
    generic_type: string;
    manufacturer?: string | null;
    mpn?: string | null;
    pins: Array<{ pin_id: string; number: string; name?: string; electrical_type?: string; required?: boolean }>;
  };
};
export type ProjectFootprintDefinitionVersion = {
  footprint_definition_id: string;
  footprint_definition_version_id: string;
  name: string;
  version: number;
  payload: CreateProjectFootprintDefinition["payload"];
};
export type CreateProjectComponentDefinition = {
  name: string;
  payload: {
    generic_type: string;
    pins: Array<{
      pin_id: string;
      number: string;
      name?: string;
      electrical_type?: string;
      required?: boolean;
    }>;
  };
};
export type CreateProjectFootprintDefinition = {
  name: string;
  payload: {
    name: string;
    graphics?: FootprintGraphic[]; models?: PackageModel[]; courtyard?: BoardPolygon | null; body_outline?: BoardPolygon | null;
    display_name?: string | null; source_url?: string | null; source_type?: string; license?: string | null; attribution?: string | null;
    pads: Array<{
      pad_id: string;
      number: string;
      x_nm: number;
      y_nm: number;
      size_x_nm: number;
      size_y_nm: number;
      copper_sides: string[];
      drill_nm?: number;
      terminal_number?: string | null; shape?: FootprintPad["shape"]; rotation_degrees?: number;
      plated?: boolean; mask_expansion_nm?: number | null; paste_enabled?: boolean; roundrect_ratio?: number; custom_outline?: PointNm[];
    }>;
  };
};
export type PackageLibrary = { packages: Array<{
  component_definition: CanonicalBoard["component_definitions"][number];
  footprint_definition: PackageFootprint;
}> };

export type PcbOperation = {
  operation_id: string;
  operation_version: 1;
  type:
    | "create_net"
    | "replace_component_package"
    | "add_builtin_library_entry"
    | "delete_net"
    | "rename_net"
    | "create_net_class"
    | "delete_net_class"
    | "assign_net_class"
    | "assign_pad_to_net"
    | "add_track_segment"
    | "delete_track"
    | "restore_track"
    | "add_via"
    | "delete_via"
    | "place_component"
    | "move_component"
    | "rotate_component"
    | "flip_component"
    | "delete_component"
    | "set_component_locked"
    | "update_component_properties"
    | "edit_board_outline"
    | "add_zone"
    | "delete_zone"
    | "add_graphic"
    | "delete_graphic"
    | "add_catalog_library_entry"
    | "remove_board_library_entry";
  payload: Record<string, unknown>;
};
