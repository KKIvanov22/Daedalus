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
