export type User = {
  user_id: string;
  email: string;
  username: string;
  display_name: string;
  created_at: string;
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
export type BoardLayer = { id: string; order: number; name: string; kind: string; enabled: boolean };
export type BoardNet = { id: string; name: string; terminal_ids: string[] };
export type BoardTrack = { id: string; net_id: string; layer_id: string; width_nm: number; segments: Array<{ start: PointNm; end: PointNm }> };
export type CanonicalBoard = { id: string; name: string; schema_version: number; revision: number; outline: { vertices: PointNm[] }; layers: BoardLayer[]; nets: BoardNet[]; traces: BoardTrack[]; vias: Array<{ id: string; net_id: string; position: PointNm; diameter_nm: number }>; components: Array<{ id: string; reference: string; position: PointNm; rotation_degrees: number; locked: boolean }> };
export type BoardEnvelope = { board_id: string; revision_id: string; revision: number; board: CanonicalBoard };
export type PcbOperation = { operation_id: string; operation_version: 1; type: "create_net" | "rename_net" | "assign_pad_to_net" | "add_track_segment" | "add_via"; payload: Record<string, unknown> };
