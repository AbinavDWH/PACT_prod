export interface AppConfig {
  apiBaseUrl: string;
  wsUrl: string;
  awsRegion: string;
  cognitoUserPoolId: string;
  cognitoClientId: string;
  isMockMode: boolean;
}

function readEnv(key: string): string {
  const raw = import.meta.env[key];
  return typeof raw === 'string' ? raw.trim() : '';
}

export function getAppConfig(): AppConfig {
  // Mock mode is strictly restricted to dev builds; production builds always disable it.
  const isMockMode = import.meta.env.DEV && readEnv('VITE_ENABLE_MOCKS') === 'true';

  return {
    apiBaseUrl: readEnv('VITE_API_BASE_URL').replace(/\/+$/, ''),
    wsUrl: readEnv('VITE_WS_URL').replace(/\/+$/, ''),
    awsRegion: readEnv('VITE_AWS_REGION') || 'ap-south-1',
    cognitoUserPoolId: readEnv('VITE_COGNITO_USER_POOL_ID'),
    cognitoClientId: readEnv('VITE_COGNITO_CLIENT_ID'),
    isMockMode,
  };
}
