export type CognitoRole = 'admin' | 'dispatcher' | 'provider' | 'field' | 'volunteer_gw';

export type PortalRoute = '/admin' | '/provider' | '/no-access';

export interface AuthUser {
  uid: string;
  email: string | null;
  groups: string[];
  orgId: string | null;
  idToken: string;
  accessToken: string;
  expiresAtMs: number;
}

export type LoginResult =
  | { status: 'authenticated'; user: AuthUser }
  | { status: 'new_password_required'; challengeUser: unknown; requiredAttributes: string[] };

export interface AuthService {
  getSession(): Promise<AuthUser | null>;
  refreshSession(): Promise<AuthUser>;
  login(username: string, password: string): Promise<LoginResult>;
  completeNewPassword(
    challengeUser: unknown,
    newPassword: string,
    attributes?: Record<string, string>,
  ): Promise<AuthUser>;
  logout(): Promise<void>;
}
