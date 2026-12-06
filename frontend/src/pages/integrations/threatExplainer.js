/**
 * Plain-English explanations of Trellix threat events, built in to the
 * portal. Nothing is sent anywhere: the explanation is put together from the
 * event's threat name, category, action and severity using the rules below,
 * which follow the naming conventions Trellix (formerly McAfee) uses in ePO
 * threat events.
 *
 * Each rule adds to the explanation; anything the rules don't recognise
 * falls back to generic wording with "low" confidence, so admins know to
 * look it up in the Trellix console.
 */

const RISK_ORDER = ['low', 'medium', 'high', 'critical'];

const raiseRisk = (risk, steps = 1) =>
  RISK_ORDER[Math.min(RISK_ORDER.length - 1, Math.max(0, RISK_ORDER.indexOf(risk) + steps))];

// ---- Threat category (event "threatcategory", shown as "Type") ----------

const CATEGORY_RULES = [
  {
    match: (type) => type.startsWith('av.reputation'),
    risk: 'medium',
    summary:
      "Trellix judged this file by its reputation: how widely it is used and trusted across Trellix's global threat intelligence and your own organisation. It did not match a known virus; the file was simply unknown or not trusted enough.",
    term: ['av.reputation', 'A reputation-based detection. The file was flagged because it is rare or untrusted, not because it matched known malware.'],
    causes: [
      'A new, rare or in-house program that Trellix has little or no reputation data for (common with installers, updaters, scripts and freeware).',
      'A genuinely malicious file that is too new to be widely known.',
    ],
  },
  {
    match: (type) => type.startsWith('av.detect.heuristics'),
    risk: 'high',
    summary:
      'The antivirus engine flagged this file because it looks and behaves like malware (a heuristic match), even though it is not an exact match for a known virus.',
    term: ['av.detect.heuristics', 'A heuristic detection: the file resembles malware in how it is built or behaves.'],
    causes: [
      'Malware that is a new variant of a known family.',
      'Occasionally, legitimate software that packs or hides its code the way malware does (a false positive).',
    ],
  },
  {
    match: (type) => type.startsWith('av.detect'),
    risk: 'high',
    summary: "The antivirus engine found a file matching Trellix's database of known malware.",
    term: ['av.detect', 'A signature detection: the file matched known malware.'],
    causes: [
      'A malicious file arrived via a download, email attachment, USB drive or another infected machine.',
    ],
  },
  {
    match: (type) => type.startsWith('av.pup'),
    risk: 'low',
    summary:
      'Trellix found a "potentially unwanted program" (PUP): software that is not a virus but is often unwanted, such as adware, browser toolbars, bundled extras or remote-access tools.',
    term: ['PUP', 'Potentially unwanted program: software that is not malicious as such but is usually unwanted or against company policy.'],
    causes: [
      'Software installed by the user, often bundled with a free download.',
      'A legitimate tool (for example a remote-access or password-recovery utility) that your policy classes as unwanted.',
    ],
  },
  {
    match: (type) => type.startsWith('av.'),
    risk: 'medium',
    summary: 'The antivirus part of Trellix Endpoint Security raised an alert about a file or program.',
    causes: [],
  },
  {
    match: (type) => type.startsWith('hip.'),
    risk: 'high',
    summary:
      'Trellix\'s exploit and intrusion prevention saw a program try something risky, such as tampering with another program\'s memory or changing protected files, registry keys or services.',
    term: ['hip', 'Host intrusion prevention / exploit prevention: rules that watch for risky behaviour rather than known files.'],
    causes: [
      'An exploit attempt against a vulnerable application (browser, Office, PDF reader).',
      'Legitimate admin or security software doing something that looks risky (a false positive).',
    ],
  },
  {
    match: (type) => type.startsWith('fw.'),
    risk: 'medium',
    summary: 'The Trellix firewall acted on network traffic to or from this laptop.',
    term: ['fw', 'Firewall event: network traffic was blocked or logged by a firewall rule.'],
    causes: ['A program tried to connect somewhere the firewall policy does not allow.', 'Inbound scanning or connection attempts from the network.'],
  },
  {
    match: (type) => type.startsWith('ids.') || type.startsWith('ips.'),
    risk: 'high',
    summary: 'Trellix detected network traffic that matches a known attack pattern.',
    term: ['ids / ips', 'Intrusion detection / prevention: network traffic matching a known attack pattern.'],
    causes: ['Another machine scanning or attacking this laptop.', 'Malware on this laptop trying to spread or contact its operator.'],
  },
  {
    match: (type) => type.startsWith('ops.'),
    risk: 'low',
    summary: 'This is an operational event (for example an update or scan task), not a threat.',
    term: ['ops', 'Operational event: housekeeping such as updates and scheduled scans.'],
    causes: ['Normal Trellix activity, or an update/scan that failed and should be checked.'],
  },
  {
    match: (type) => type.startsWith('policy.'),
    risk: 'low',
    summary: 'A Trellix policy rule was triggered.',
    causes: ['Something on the laptop did what your Trellix policy is set to flag.'],
  },
];

// ---- Threat name (event "threatname") -----------------------------------

const NAME_RULES = [
  {
    match: /^eicar/i,
    risk: 'low',
    override: true,
    headline: 'This is the harmless EICAR antivirus test file.',
    summary: 'This is the EICAR test file, a harmless file used to check that antivirus is working.',
    term: ['EICAR', 'An industry-standard, harmless antivirus test file.'],
    causes: ['Someone tested the antivirus on purpose.'],
    actions: ['Confirm with the user or IT team that this was a deliberate test. No other action is needed.'],
  },
  {
    match: /ransom/i,
    risk: 'critical',
    summary: 'The name indicates ransomware: malware that encrypts files and demands payment.',
    term: ['Ransom', 'Ransomware: malware that locks or encrypts files and demands payment.'],
    causes: ['A malicious attachment, download or compromised remote access.'],
    actions: [
      'Disconnect the laptop from the network immediately (unplug the cable / turn off Wi-Fi) if the action does not show it was blocked.',
      'Escalate to your security lead before doing anything else on the device.',
    ],
  },
  {
    match: /^ATP\//i,
    summary:
      'Trellix Adaptive Threat Protection (ATP) checks unfamiliar files against reputation data before they run. "Suspect" means it considered this file suspicious; the code after "!" is part of the file\'s fingerprint (hash), not the name of a virus.',
    term: ['ATP/Suspect!<code>', 'Adaptive Threat Protection flagged the file as suspicious. The code after "!" is part of the file\'s hash, used to identify that exact file.'],
  },
  {
    match: /^Real ?Protect/i,
    risk: 'high',
    summary: 'Real Protect is Trellix\'s behaviour-based machine-learning engine: it flagged this program because of what it was doing, not because it matched a known file.',
    term: ['Real Protect', 'Behaviour-based machine-learning detection in Trellix ATP.'],
  },
  {
    match: /^JTI\//i,
    summary: 'A JTI rule (the rules engine behind Trellix Adaptive Threat Protection) matched this file or process.',
    term: ['JTI', "The rules engine inside Trellix Adaptive Threat Protection that decides whether to block files based on reputation and behaviour."],
  },
  {
    match: /^Artemis!/i,
    risk: 'high',
    summary: 'Artemis is Trellix\'s cloud lookup: the file\'s fingerprint was checked online and Trellix\'s threat intelligence considers it malicious.',
    term: ['Artemis!<code>', "A detection from Trellix's cloud reputation lookup (Global Threat Intelligence). The code is part of the file's hash."],
    causes: ['Usually genuine malware; occasionally a very new or unusual legitimate program.'],
  },
  {
    match: /^RDN\//i,
    risk: 'high',
    summary: 'This is a cloud-based detection from Trellix\'s threat intelligence, often for new malware variants.',
    term: ['RDN/', "A detection from Trellix's cloud threat intelligence."],
  },
  {
    match: /^(PUP|PUA|Adware)/i,
    risk: 'low',
    summary: 'The name marks this as adware or a potentially unwanted program rather than a virus.',
  },
  {
    match: /^(JS|VBS|HTML|PS|PowerShell|BAT|Script|Office|O97M|X97M|W97M)[/!-]/i,
    risk: 'high',
    summary: 'The name indicates a malicious script or document macro, usually delivered through a web page, email attachment or Office document.',
    term: ['JS / VBS / PS / O97M', 'Prefixes for script types: JavaScript, VBScript, PowerShell, Office macros.'],
    causes: ['A malicious email attachment or a compromised web page.'],
  },
  {
    match: /^(Trojan|Backdoor|PWS|Spyware|Keylogger|Worm|Virus|Exploit|Downloader|Dropper|W32|W64|Win32|Win64|Generic)/i,
    risk: 'high',
    summary: 'The name follows the format Trellix uses for known malware families (for example Trojan, Backdoor, Exploit, or a generic family detection).',
    term: ['Trojan / Generic / W32', 'Malware family names: what kind of malware it is and which platform it targets.'],
  },
];

// ---- Action taken (event "threatactiontaken") ---------------------------

const describeAction = (rawAction) => {
  const action = String(rawAction || '').toLowerCase();
  const fromJti = action.includes('jticlient');
  const sourceNote = fromJti ? ' by the Adaptive Threat Protection (JTI) client' : '';

  if (!action) {
    return { stopped: null, text: 'The event does not say what Trellix did about it. Check the event in the Trellix console.' };
  }
  if (action.includes('would')) {
    return {
      stopped: false,
      text: `It was NOT stopped. "${rawAction}" means Trellix is in observe/report mode: it reports what it would have done but lets the file run.`,
      term: [rawAction, 'Observe mode: Trellix logged the detection but did not block it.'],
    };
  }
  if (/(block|den(y|ied)|prevent|terminat|kill|contain)/.test(action)) {
    return {
      stopped: true,
      text: `Yes. The file or action was blocked${sourceNote}, so it was not allowed to run or complete.`,
      term: [rawAction, `Blocked${sourceNote}: Trellix stopped it from running.`],
    };
  }
  if (/(delet|remov|quarantin|moved|clean)/.test(action)) {
    return {
      stopped: true,
      text: `Yes. Trellix ${action.includes('clean') ? 'cleaned' : 'removed or quarantined'} the file${sourceNote}.`,
      term: [rawAction, 'Trellix cleaned, deleted or quarantined the file.'],
    };
  }
  if (/(none|allow|detect|log|alert|no action|ignored|pass)/.test(action)) {
    return {
      stopped: false,
      text: `Probably not. "${rawAction}" suggests Trellix only recorded the event and did not block or remove anything.`,
      term: [rawAction, 'Trellix logged the event without stopping it.'],
    };
  }
  return {
    stopped: null,
    text: `Trellix recorded the action "${rawAction}". Check the event in the Trellix console to confirm whether it was stopped.`,
  };
};

// ---- Severity (event "threatseverity") -----------------------------------

// ePO records threat severity on a syslog-style scale, where LOWER numbers
// are MORE severe.
const NUMERIC_SEVERITY = {
  0: 'Emergency (the most severe level)',
  1: 'Alert (very severe)',
  2: 'Critical (severe)',
  3: 'Error (significant)',
  4: 'Warning (moderate)',
  5: 'Notice (low)',
  6: 'Informational (lowest)',
};

const describeSeverity = (rawSeverity) => {
  const text = String(rawSeverity ?? '').trim();
  if (!text) return '';
  if (/^\d$/.test(text) && NUMERIC_SEVERITY[text]) {
    return `Severity ${text} means "${NUMERIC_SEVERITY[text]}". Trellix ePO counts from 0 to 6, and lower numbers are MORE severe. This is the rating Trellix gives the detection type, not proof of harm: check the action taken as well.`;
  }
  return `Trellix rated this "${text}".`;
};

/**
 * Build a plain-English explanation of a normalized Trellix threat event
 * (as returned by /integrations/trellix/threats/).
 *
 * `occurrences` is how many times this exact threat was seen on the device.
 */
export function explainThreat(event, { occurrences = 1 } = {}) {
  const name = String(event?.threat_name || '').trim();
  const type = String(event?.threat_type || '').trim();
  const typeKey = type.toLowerCase();

  const category = CATEGORY_RULES.find((rule) => rule.match(typeKey));
  const nameRules = NAME_RULES.filter((rule) => rule.match.test(name));
  const override = nameRules.find((rule) => rule.override);
  const action = describeAction(event?.action_taken);

  // Risk: start from what the detection is, then adjust for the outcome.
  let risk = 'medium';
  if (category?.risk) risk = category.risk;
  nameRules.forEach((rule) => {
    if (rule.risk && RISK_ORDER.indexOf(rule.risk) > RISK_ORDER.indexOf(risk)) risk = rule.risk;
  });
  if (override) risk = override.risk;
  const baseRisk = risk;
  if (!override) {
    if (action.stopped === true && risk !== 'critical') risk = raiseRisk(risk, -1);
    if (action.stopped === false) risk = raiseRisk(risk, 1);
  }

  const summaries = [
    ...(override ? [] : [category?.summary]),
    ...nameRules.map((rule) => rule.summary),
  ].filter(Boolean);
  const what_happened = summaries.length
    ? summaries.join(' ')
    : `Trellix raised a "${type || 'threat'}" alert${name ? ` called "${name}"` : ''}. This portal has no built-in description for it, so look it up in the Trellix console or the Trellix knowledge base.`;

  let headline;
  if (override) headline = override.headline;
  else if (action.stopped === true) headline = `Trellix stopped a ${baseRisk === 'low' ? 'low-risk item' : 'suspicious file'} on this laptop.`;
  else if (action.stopped === false) headline = 'Trellix flagged something on this laptop but did not stop it.';
  else headline = `Trellix raised a "${type || 'security'}" alert on this laptop.`;

  const riskReasons = {
    low: 'Low: either the item is not harmful as such, or Trellix stopped it and nothing points to an infection.',
    medium: 'Medium: worth a look to find out what the file is, but there is no sign it caused harm.',
    high: 'High: this could be real malware or an attack. Check the device soon.',
    critical: 'Critical: treat this as an active incident until proven otherwise.',
  };
  let risk_explanation = riskReasons[risk];
  if (action.stopped === true && risk !== baseRisk) {
    risk_explanation += ' The rating is one step lower because Trellix blocked or removed it.';
  } else if (action.stopped === false && risk !== baseRisk) {
    risk_explanation += ' The rating is one step higher because it was not stopped.';
  }

  const likely_causes = [
    ...(override ? override.causes : [...(category?.causes || []), ...nameRules.flatMap((rule) => rule.causes || [])]),
  ];
  if (occurrences >= 5 && action.stopped === true && !override) {
    likely_causes.unshift(
      `It was blocked ${occurrences} times, which usually means something on the laptop keeps trying to start the same file: a startup item, scheduled task, auto-updater, browser extension or background service.`
    );
  }
  if (!likely_causes.length) likely_causes.push('Not enough detail in the event to say; look up the full event in the Trellix console.');

  const recommended_actions = override?.actions ? [...override.actions] : [];
  if (!override) {
    nameRules.forEach((rule) => (rule.actions || []).forEach((step) => recommended_actions.push(step)));
    recommended_actions.push(
      'Open the event in the Trellix console (ePO) and note the full file path, file hash (SHA-256/MD5) and the process that started it.'
    );
    if (typeKey.startsWith('av.reputation') || /^(ATP|JTI|Artemis|RDN)/i.test(name)) {
      recommended_actions.push(
        'Search for the full hash on virustotal.com. If many antivirus engines call it malicious, treat it as malware; if it is a known, signed program, it is probably safe.'
      );
      recommended_actions.push(
        'If the file is legitimate business software, ask your Trellix admin to approve it (set its reputation to "Known trusted" in TIE/ATP) so it stops being blocked.'
      );
    }
    if (occurrences >= 5 && action.stopped === true) {
      recommended_actions.push(
        'Find what keeps launching it: check Task Manager > Startup apps, Task Scheduler and browser extensions on the laptop, and remove the entry if the file is not needed.'
      );
    }
    if (action.stopped === false) {
      recommended_actions.push(
        'Because it was not stopped, run a full on-demand scan on the laptop and consider isolating it from the network until you know what the file is.'
      );
    } else if (risk === 'high' || risk === 'critical') {
      recommended_actions.push('Run a full on-demand scan on the laptop to make sure nothing else was missed.');
    }
    recommended_actions.push('If you are unsure, ask the user what they were doing at the time and escalate to your security lead.');
  }

  const technical_terms = [category?.term, ...nameRules.map((rule) => rule.term), action.term]
    .filter(Boolean)
    .map(([term, meaning]) => ({ term, meaning }));

  const recognised = (category ? 1 : 0) + (nameRules.length ? 1 : 0);
  const confidence = override ? 'high' : ['low', 'medium', 'high'][recognised];

  return {
    headline,
    what_happened,
    was_it_stopped: action.text,
    risk_level: risk,
    risk_explanation,
    severity_meaning: describeSeverity(event?.severity),
    likely_causes,
    recommended_actions,
    technical_terms,
    confidence,
  };
}

export default explainThreat;
