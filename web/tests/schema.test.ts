import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import Ajv2020 from 'ajv/dist/2020';
import addFormats from 'ajv-formats';
import { describe, expect, it } from 'vitest';
import { MOCK_AGENT_EVENTS } from '../src/mocks/mockEvents';

describe('Mock fixtures against shared/events_schema.json', () => {
  it('validates every mock agent event against the locked JSON Schema (v2.0.0)', () => {
    const schemaPath = resolve(__dirname, '../../shared/events_schema.json');
    const schema = JSON.parse(readFileSync(schemaPath, 'utf-8')) as Record<string, unknown>;

    const ajv = new Ajv2020({ strict: false, allErrors: true });
    addFormats(ajv);
    const validate = ajv.compile(schema);

    expect(MOCK_AGENT_EVENTS.length).toBeGreaterThan(0);
    for (const ev of MOCK_AGENT_EVENTS) {
      const valid = validate(ev);
      expect(valid, ajv.errorsText(validate.errors)).toBe(true);
    }
  });
});
