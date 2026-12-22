import type { GatewayRow } from '../provider/types';
import type {
  AdminDecisionActionRequest,
  AdminDecisionActionResponse,
  Offer,
  ProjectedRequest,
} from './types';

interface ListResponse<T> {
  items: T[];
  next_cursor: string | null;
}

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;

  constructor(status: number, code: string, message: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

async function parseError(resp: Response): Promise<ApiError> {
  try {
    const body = (await resp.json()) as { code?: string; message?: string };
    return new ApiError(
      resp.status,
      body.code ?? 'API_ERROR',
      body.message ?? `Request failed (${resp.status})`,
    );
  } catch {
    return new ApiError(resp.status, 'API_ERROR', `Request failed (${resp.status})`);
  }
}

export async function fetchOffers(
  apiBaseUrl: string,
  token: string,
  fetchFn: typeof fetch = fetch,
): Promise<Offer[]> {
  const resp = await fetchFn(`${apiBaseUrl}/api/v1/offers?limit=200`, {
    headers: {
      Authorization: `Bearer ${token}`,
      Accept: 'application/json',
    },
  });
  if (!resp.ok) {
    throw await parseError(resp);
  }
  const data = (await resp.json()) as ListResponse<Offer>;
  return Array.isArray(data.items) ? data.items : [];
}

export async function fetchRequests(
  apiBaseUrl: string,
  token: string,
  fetchFn: typeof fetch = fetch,
): Promise<ProjectedRequest[]> {
  const resp = await fetchFn(`${apiBaseUrl}/api/v1/requests?limit=200`, {
    headers: {
      Authorization: `Bearer ${token}`,
      Accept: 'application/json',
    },
  });
  if (!resp.ok) {
    throw await parseError(resp);
  }
  const data = (await resp.json()) as ListResponse<ProjectedRequest>;
  return Array.isArray(data.items) ? data.items : [];
}

export async function submitAdminDecisionAction(
  apiBaseUrl: string,
  token: string,
  decisionId: string,
  payload: AdminDecisionActionRequest,
  fetchFn: typeof fetch = fetch,
): Promise<AdminDecisionActionResponse> {
  const resp = await fetchFn(
    `${apiBaseUrl}/api/v1/admin/decisions/${encodeURIComponent(decisionId)}/action`,
    {
      method: 'POST',
      headers: {
        Authorization: `Bearer ${token}`,
        'Content-Type': 'application/json',
        Accept: 'application/json',
      },
      body: JSON.stringify(payload),
    },
  );
  if (!resp.ok) {
    throw await parseError(resp);
  }
  return (await resp.json()) as AdminDecisionActionResponse;
}

export async function moderateGatewayStatus(
  apiBaseUrl: string,
  token: string,
  gatewayId: string,
  gatewayStatus: 'active' | 'suspended',
  reason?: string,
  fetchFn: typeof fetch = fetch,
): Promise<GatewayRow> {
  const resp = await fetchFn(
    `${apiBaseUrl}/api/v1/admin/gateways/${encodeURIComponent(gatewayId)}/status`,
    {
      method: 'POST',
      headers: {
        Authorization: `Bearer ${token}`,
        'Content-Type': 'application/json',
        Accept: 'application/json',
      },
      body: JSON.stringify({
        gateway_status: gatewayStatus,
        ...(reason ? { reason } : {}),
      }),
    },
  );
  if (!resp.ok) {
    throw await parseError(resp);
  }
  return (await resp.json()) as GatewayRow;
}
