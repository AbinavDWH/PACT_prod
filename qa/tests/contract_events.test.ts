import { readdirSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';
import YAML from 'yaml';

const ROOT = resolve(__dirname, '../..');

function extractSchemaEventTypes(): Set<string> {
  const schemaPath = resolve(ROOT, 'shared/events_schema.json');
  const schema = JSON.parse(readFileSync(schemaPath, 'utf-8')) as {
    $defs: Record<string, { properties?: { type?: { const?: string } } }>;
  };
  const types = new Set<string>();
  for (const def of Object.values(schema.$defs)) {
    const c = def?.properties?.type?.const;
    if (typeof c === 'string') {
      types.add(c);
    }
  }
  return types;
}

function extractBackendEmittedEventTypes(): Set<string> {
  const agentsDir = resolve(ROOT, 'services/pipeline/agents');
  const pyFiles = readdirSync(agentsDir).filter((f) => f.endsWith('.py'));
  const emitted = new Set<string>();
  const emitRe =
    /\b(?:emit|emit_safely|_emit)\(\s*[^,]+,\s*(?:[^,]+,\s*)?["']([a-z0-9_.]+)["']/g;

  for (const file of pyFiles) {
    const content = readFileSync(resolve(agentsDir, file), 'utf-8');
    let match: RegExpExecArray | null;
    while ((match = emitRe.exec(content)) !== null) {
      if (match[1]) emitted.add(match[1]);
    }
  }
  return emitted;
}

function extractWebSubscribedEventTypes(): Set<string> {
  const eventsTs = readFileSync(resolve(ROOT, 'web/src/ws/events.ts'), 'utf-8');
  const runStateTs = readFileSync(resolve(ROOT, 'web/src/admin/runState.ts'), 'utf-8');

  const subscribed = new Set<string>();
  const listMatch = eventsTs.match(/VALID_EVENT_TYPES\s*=\s*new Set<string>\(\[([\s\S]*?)\]\)/);
  if (listMatch?.[1]) {
    const itemRe = /'([a-z0-9_.]+)'/g;
    let m: RegExpExecArray | null;
    while ((m = itemRe.exec(listMatch[1])) !== null) {
      if (m[1]) subscribed.add(m[1]);
    }
  }

  const caseRe = /case\s+'([a-z0-9_.]+)'\s*:/g;
  let cm: RegExpExecArray | null;
  while ((cm = caseRe.exec(runStateTs)) !== null) {
    if (cm[1]) subscribed.add(cm[1]);
  }
  return subscribed;
}

describe('KEH-08 Contract Verification', () => {
  it('fails if web/ subscribes to any event type that the backend never emits or that is missing from events_schema.json', () => {
    const schemaTypes = extractSchemaEventTypes();
    const backendEmitted = extractBackendEmittedEventTypes();
    const webSubscribed = extractWebSubscribedEventTypes();

    expect(webSubscribed.size).toBeGreaterThan(0);

    for (const evType of webSubscribed) {
      expect(
        schemaTypes.has(evType),
        `web/ subscribes to "${evType}" which is missing from shared/events_schema.json`,
      ).toBe(true);
      expect(
        backendEmitted.has(evType),
        `web/ subscribes to "${evType}" which is never emitted in services/pipeline/agents/*.py`,
      ).toBe(true);
    }
  });

  it('verifies every /api/v1/ path called by web/ exists in shared/openapi_gateway.yaml', () => {
    const specRaw = readFileSync(resolve(ROOT, 'shared/openapi_gateway.yaml'), 'utf-8');
    const spec = YAML.parse(specRaw) as { paths: Record<string, unknown> };
    const openApiPaths = new Set(Object.keys(spec.paths));

    const webFiles = [
      resolve(ROOT, 'web/src/ws/client.ts'),
      resolve(ROOT, 'web/src/admin/api.ts'),
      resolve(ROOT, 'web/src/provider/api.ts'),
    ];

    const pathRe = /\/api\/v1\/[^\s`'"?]+/gi;
    for (const file of webFiles) {
      const content = readFileSync(file, 'utf-8');
      const matches = content.match(pathRe) ?? [];
      for (const rawPath of matches) {
        const normalized = rawPath
          .replace(/\$\{encodeURIComponent\([^)]+\)\}/g, '{id}')
          .replace(/\$\{[^}]+\}/g, '{id}');
        expect(
          openApiPaths.has(normalized),
          `${file} calls "${normalized}" which is not in shared/openapi_gateway.yaml`,
        ).toBe(true);
      }
    }
  });
});
