/**
 * SupportFlow AI Authentication Type Definitions.
 *
 * Accurately models FastAPI Pydantic authentication schemas from backend/app/schemas/auth.py
 * and API error envelopes from backend/app/main.py.
 */

export interface UserLoginRequest {
  email: string;
  password: string;
  client_type?: 'browser' | 'mobile' | 'cli';
}

export interface UserResponse {
  id: string;
  email: string;
  full_name: string;
  is_active: boolean;
  is_verified: boolean;
  created_at: string;
}

export interface AuthTokenResponse {
  access_token: string;
  token_type: string;
  expires_in: number;
  refresh_token: string | null;
  csrf_token: string | null;
  user: UserResponse;
}

export interface TokenRefreshRequest {
  refresh_token?: string | null;
}

export interface TokenRefreshResponse {
  access_token: string;
  token_type: string;
  expires_in: number;
  refresh_token: string | null;
  csrf_token: string | null;
}

export interface UserWorkspaceMembershipSummary {
  workspace_id: string;
  workspace_name: string;
  workspace_slug: string;
  role: string;
  status: string;
}

export interface UserProfileResponse extends UserResponse {
  workspaces: UserWorkspaceMembershipSummary[];
}

export interface LogoutRequest {
  refresh_token?: string | null;
}

export interface MessageResponse {
  message: string;
}

export interface ApiErrorDetail {
  code?: number | string;
  message: string;
  details?: unknown;
}

export interface ApiErrorResponse {
  error?: ApiErrorDetail;
  detail?: string | Array<{ loc?: (string | number)[]; msg?: string; type?: string }>;
}
