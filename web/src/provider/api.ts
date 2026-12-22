import { ApiError } from '../admin/api';
import type { Offer } from '../admin/types';
import type { ProjectedMatch, RevealMatchResult, UpsertOfferPayload } from './types';

interface ListResponse<T> {
  items: T[];
  next_cursor: string | null;
}

async function parseApiError(resp: Response): Promise<ApiError> {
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

export async function fetchMatches(
  apiBaseUrl: string,
  token: string,
  fetchFn: typeof fetch = fetch,
): Promise<ProjectedMatch[]> {
  const resp = await fetchFn(`${apiBaseUrl}/api/v1/matches?limit=100`, {
    headers: {
      Authorization: `Bearer ${token}`,
      Accept: 'application/json',
    },
  });
  if (!resp.ok) {
    throw await parseApiError(resp);
  }
  const body = (await resp.json()) as ListResponse<ProjectedMatch>;
  return Array.isArray(body.items) ? body.items : [];
}

export async function revealMatchLocation(
  apiBaseUrl: string,
  token: string,
  matchId: string,
  reason?: string,
  fetchFn: typeof fetch = fetch,
): Promise<RevealMatchResult> {
  const resp = await fetchFn(
    `${apiBaseUrl}/api/v1/matches/${encodeURIComponent(matchId)}/reveal`,
    {
      method: 'POST',
      headers: {
        Authorization: `Bearer ${token}`,
        'Content-Type': 'application/json',
        Accept: 'application/json',
      },
      body: JSON.stringify(reason ? { reason } : {}),
    },
  );
  if (!resp.ok) {
    throw await parseApiError(resp);
  }
  return (await resp.json()) as RevealMatchResult;
}

export async function upsertOffer(
  apiBaseUrl: string,
  token: string,
  payload: UpsertOfferPayload,
  fetchFn: typeof fetch = fetch,
): Promise<Offer> {
  const resp = await fetchFn(`${apiBaseUrl}/api/v1/offers`, {
    method: 'POST',
    headers: {
      Authorization: `Bearer ${token}`,
      'Content-Type': 'application/json',
      Accept: 'application/json',
    },
    body: JSON.stringify(payload),
  });
  if (!resp.ok) {
    throw await parseApiError(resp);
  }
  return (await resp.json()) as Offer;
}
