import {
  AuthenticationDetails,
  CognitoUser,
  CognitoUserPool,
  CognitoUserSession,
} from 'amazon-cognito-identity-js';
import type { AppConfig } from '../config/env';
import { userFromTokens } from './jwt';
import type { AuthService, AuthUser, LoginResult } from './types';

function sessionToUser(session: CognitoUserSession): AuthUser {
  const idToken = session.getIdToken().getJwtToken();
  const accessToken = session.getAccessToken().getJwtToken();
  return userFromTokens(idToken, accessToken);
}

export class CognitoAuthService implements AuthService {
  private readonly userPool: CognitoUserPool;

  constructor(config: Pick<AppConfig, 'cognitoUserPoolId' | 'cognitoClientId'>) {
    if (!config.cognitoUserPoolId || !config.cognitoClientId) {
      throw new Error('Missing Cognito User Pool ID or Client ID configuration');
    }
    this.userPool = new CognitoUserPool({
      UserPoolId: config.cognitoUserPoolId,
      ClientId: config.cognitoClientId,
    });
  }

  getSession(): Promise<AuthUser | null> {
    const currentUser = this.userPool.getCurrentUser();
    if (!currentUser) {
      return Promise.resolve(null);
    }
    return new Promise((resolve, reject) => {
      currentUser.getSession((err: Error | null, session: CognitoUserSession | null) => {
        if (err) {
          reject(err);
          return;
        }
        if (!session || !session.isValid()) {
          resolve(null);
          return;
        }
        resolve(sessionToUser(session));
      });
    });
  }

  refreshSession(): Promise<AuthUser> {
    const currentUser = this.userPool.getCurrentUser();
    if (!currentUser) {
      return Promise.reject(new Error('No active Cognito user session'));
    }
    return new Promise((resolve, reject) => {
      currentUser.getSession((err: Error | null, session: CognitoUserSession | null) => {
        if (err || !session) {
          reject(err ?? new Error('Unable to load Cognito session'));
          return;
        }
        const refreshToken = session.getRefreshToken();
        currentUser.refreshSession(
          refreshToken,
          (refreshErr: Error | null, refreshed: CognitoUserSession | null) => {
            if (refreshErr || !refreshed) {
              reject(refreshErr ?? new Error('Failed to refresh Cognito session'));
              return;
            }
            resolve(sessionToUser(refreshed));
          },
        );
      });
    });
  }

  login(username: string, password: string): Promise<LoginResult> {
    const cognitoUser = new CognitoUser({
      Username: username.trim(),
      Pool: this.userPool,
    });
    const authDetails = new AuthenticationDetails({
      Username: username.trim(),
      Password: password,
    });

    return new Promise((resolve, reject) => {
      cognitoUser.authenticateUser(authDetails, {
        onSuccess: (session) => {
          resolve({ status: 'authenticated', user: sessionToUser(session) });
        },
        onFailure: (err: Error) => {
          reject(err);
        },
        newPasswordRequired: (userAttributes) => {
          const required = Object.keys(userAttributes ?? {}).filter(
            (k) => k !== 'email_verified' && k !== 'phone_number_verified',
          );
          resolve({
            status: 'new_password_required',
            challengeUser: cognitoUser,
            requiredAttributes: required,
          });
        },
      });
    });
  }

  completeNewPassword(
    challengeUser: unknown,
    newPassword: string,
    attributes?: Record<string, string>,
  ): Promise<AuthUser> {
    if (!(challengeUser instanceof CognitoUser)) {
      return Promise.reject(new Error('Invalid Cognito challenge session'));
    }
    return new Promise((resolve, reject) => {
      challengeUser.completeNewPasswordChallenge(newPassword, attributes ?? {}, {
        onSuccess: (session) => {
          resolve(sessionToUser(session));
        },
        onFailure: (err: Error) => {
          reject(err);
        },
      });
    });
  }

  async logout(): Promise<void> {
    const currentUser = this.userPool.getCurrentUser();
    if (currentUser) {
      currentUser.signOut();
    }
  }
}
