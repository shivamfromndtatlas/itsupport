import { explainThreat } from './threatExplainer';

// The event from the SAM-ANDT1065 laptop in the Trellix device view.
const ATP_EVENT = {
  threat_name: 'ATP/Suspect!0d8e9e7eba51',
  threat_type: 'av.reputation',
  severity: '2',
  action_taken: 'jticlient.blocked',
  device_name: 'SAM-ANDT1065',
};

describe('explainThreat', () => {
  test('explains a blocked ATP reputation detection in plain English', () => {
    const result = explainThreat(ATP_EVENT, { occurrences: 151 });

    expect(result.headline).toMatch(/stopped/i);
    expect(result.was_it_stopped).toMatch(/^Yes/);
    expect(result.was_it_stopped).toMatch(/JTI/);
    expect(result.what_happened).toMatch(/reputation/i);
    expect(result.what_happened).toMatch(/hash/i);
    // medium reputation risk, one step lower because it was blocked
    expect(result.risk_level).toBe('low');
    expect(result.severity_meaning).toMatch(/Critical/);
    expect(result.severity_meaning).toMatch(/lower numbers are MORE severe/);
    expect(result.likely_causes[0]).toMatch(/151 times/);
    expect(result.recommended_actions.join(' ')).toMatch(/virustotal/i);
    expect(result.recommended_actions.join(' ')).toMatch(/Task Scheduler/);
    expect(result.technical_terms.map((t) => t.term)).toEqual(
      expect.arrayContaining(['av.reputation', 'jticlient.blocked'])
    );
    expect(result.confidence).toBe('high');
  });

  test('observe-mode "would block" is treated as not stopped and raises risk', () => {
    const result = explainThreat({ ...ATP_EVENT, action_taken: 'Would Block' });

    expect(result.was_it_stopped).toMatch(/NOT stopped/);
    expect(result.risk_level).toBe('high');
    expect(result.recommended_actions.join(' ')).toMatch(/full on-demand scan/);
  });

  test('ransomware stays critical even when blocked', () => {
    const result = explainThreat({
      threat_name: 'Ransom-Lockbit!ABC',
      threat_type: 'av.detect',
      action_taken: 'Deleted',
    });

    expect(result.risk_level).toBe('critical');
    expect(result.recommended_actions[0]).toMatch(/Disconnect/);
  });

  test('EICAR test file is recognised as harmless', () => {
    const result = explainThreat({ threat_name: 'EICAR test file', threat_type: 'av.detect', action_taken: 'Deleted' });

    expect(result.risk_level).toBe('low');
    expect(result.headline).toMatch(/harmless/);
    expect(result.recommended_actions).toHaveLength(1);
  });

  test('unknown alerts fall back to generic guidance with low confidence', () => {
    const result = explainThreat({ threat_name: 'Something odd', threat_type: 'xyz.unknown', action_taken: 'weird' });

    expect(result.confidence).toBe('low');
    expect(result.what_happened).toMatch(/no built-in description/);
    expect(result.was_it_stopped).toMatch(/Trellix console/);
    expect(result.likely_causes.length).toBeGreaterThan(0);
  });

  test('text severities are passed through', () => {
    expect(explainThreat({ ...ATP_EVENT, severity: 'High' }).severity_meaning).toBe('Trellix rated this "High".');
  });
});
