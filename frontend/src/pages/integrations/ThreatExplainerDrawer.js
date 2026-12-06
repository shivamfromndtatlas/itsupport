import React, { useMemo } from 'react';
import {
  Alert,
  Box,
  Chip,
  Divider,
  Drawer,
  IconButton,
  Stack,
  Tooltip,
  Typography,
} from '@mui/material';
import CloseIcon from '@mui/icons-material/Close';
import TipsAndUpdatesIcon from '@mui/icons-material/TipsAndUpdates';
import { explainThreat } from './threatExplainer';

const RISK_COLORS = {
  low: 'success',
  medium: 'warning',
  high: 'error',
  critical: 'error',
};

const sameThreat = (a, b) =>
  ['threat_name', 'threat_type', 'action_taken', 'device_name'].every(
    (key) => String(a?.[key] || '').toLowerCase() === String(b?.[key] || '').toLowerCase()
  );

function Section({ title, children }) {
  return (
    <Box sx={{ mb: 2.5 }}>
      <Typography variant="overline" color="text.secondary" fontWeight={800} sx={{ letterSpacing: 0.6 }}>
        {title}
      </Typography>
      {children}
    </Box>
  );
}

export function ExplainThreatButton({ onClick }) {
  return (
    <Tooltip title="Explain in simple English">
      <IconButton
        size="small"
        color="primary"
        aria-label="Explain in simple English"
        onClick={(e) => {
          e.stopPropagation();
          onClick();
        }}
      >
        <TipsAndUpdatesIcon fontSize="small" />
      </IconButton>
    </Tooltip>
  );
}

/**
 * Side panel explaining one Trellix threat event in plain English. The
 * explanation is built in the browser from the event's own fields; nothing
 * is sent to any outside service.
 */
function ThreatExplainerDrawer({ event, relatedEvents = [], onClose }) {
  const occurrences = useMemo(
    () => (event ? relatedEvents.filter((other) => sameThreat(other, event)) : []),
    [event, relatedEvents]
  );

  const seenRange = useMemo(() => {
    const times = occurrences
      .map((item) => new Date(item.detected_at).getTime())
      .filter((time) => !Number.isNaN(time))
      .sort((a, b) => a - b);
    if (!times.length) return null;
    return { first: new Date(times[0]), last: new Date(times[times.length - 1]) };
  }, [occurrences]);

  const explanation = useMemo(
    () => (event ? explainThreat(event, { occurrences: Math.max(occurrences.length, 1) }) : null),
    [event, occurrences.length]
  );

  return (
    <Drawer
      anchor="right"
      open={Boolean(event)}
      onClose={onClose}
      sx={{ zIndex: (theme) => theme.zIndex.modal + 1 }}
      PaperProps={{ sx: { width: { xs: '100%', sm: 520 } } }}
    >
      <Stack
        direction="row"
        alignItems="center"
        spacing={1.25}
        sx={{ px: 2.5, py: 2, borderBottom: '1px solid', borderColor: 'divider' }}
      >
        <TipsAndUpdatesIcon color="primary" />
        <Box sx={{ flex: 1, minWidth: 0 }}>
          <Typography variant="subtitle1" fontWeight={800}>
            What does this alert mean?
          </Typography>
          <Typography variant="caption" color="text.secondary" noWrap component="div">
            {event?.threat_name || event?.threat_type || 'Threat event'}
          </Typography>
        </Box>
        <IconButton size="small" onClick={onClose} aria-label="Close">
          <CloseIcon fontSize="small" />
        </IconButton>
      </Stack>

      <Box sx={{ px: 2.5, py: 2, overflowY: 'auto', flex: 1 }}>
        <Stack direction="row" spacing={1} useFlexGap flexWrap="wrap" sx={{ mb: 2 }}>
          {event?.threat_type && <Chip size="small" label={event.threat_type} variant="outlined" />}
          {event?.action_taken && <Chip size="small" label={event.action_taken} variant="outlined" />}
          {event?.severity !== undefined && event?.severity !== null && event?.severity !== '' && (
            <Chip size="small" label={`Severity ${event.severity}`} variant="outlined" />
          )}
        </Stack>
        {occurrences.length > 1 && seenRange && (
          <Alert severity="info" variant="outlined" sx={{ mb: 2 }}>
            Seen <strong>{occurrences.length} times</strong> on this device, from{' '}
            {seenRange.first.toLocaleString()} to {seenRange.last.toLocaleString()}.
          </Alert>
        )}

        {explanation && (
          <>
            <Typography variant="h6" fontWeight={800} sx={{ mb: 1.5, lineHeight: 1.35 }}>
              {explanation.headline}
            </Typography>

            <Stack direction="row" spacing={1} alignItems="center" sx={{ mb: 2.5 }}>
              <Chip
                size="small"
                label={`Risk: ${explanation.risk_level}`}
                color={RISK_COLORS[explanation.risk_level] || 'default'}
                sx={{ textTransform: 'capitalize', fontWeight: 700 }}
              />
              <Tooltip title="How well the built-in guide recognises this alert's name and type">
                <Chip
                  size="small"
                  variant="outlined"
                  label={`Match: ${explanation.confidence}`}
                  sx={{ textTransform: 'capitalize' }}
                />
              </Tooltip>
            </Stack>

            <Section title="What happened">
              <Typography variant="body2">{explanation.what_happened}</Typography>
            </Section>

            <Section title="Was it stopped?">
              <Typography variant="body2">{explanation.was_it_stopped}</Typography>
            </Section>

            <Section title="How serious is it?">
              <Typography variant="body2">{explanation.risk_explanation}</Typography>
              {explanation.severity_meaning && (
                <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>
                  {explanation.severity_meaning}
                </Typography>
              )}
            </Section>

            {explanation.likely_causes.length > 0 && (
              <Section title="Likely causes">
                <Box component="ul" sx={{ pl: 2.5, my: 0.5 }}>
                  {explanation.likely_causes.map((cause, index) => (
                    <Typography component="li" variant="body2" key={index} sx={{ mb: 0.5 }}>
                      {cause}
                    </Typography>
                  ))}
                </Box>
              </Section>
            )}

            {explanation.recommended_actions.length > 0 && (
              <Section title="What to do next">
                <Box component="ol" sx={{ pl: 2.5, my: 0.5 }}>
                  {explanation.recommended_actions.map((step, index) => (
                    <Typography component="li" variant="body2" key={index} sx={{ mb: 0.75 }}>
                      {step}
                    </Typography>
                  ))}
                </Box>
              </Section>
            )}

            {explanation.technical_terms.length > 0 && (
              <Section title="Jargon explained">
                <Stack spacing={1} sx={{ mt: 0.5 }}>
                  {explanation.technical_terms.map(({ term, meaning }) => (
                    <Box key={term}>
                      <Typography variant="body2" fontWeight={700} sx={{ fontFamily: 'monospace' }}>
                        {term}
                      </Typography>
                      <Typography variant="body2" color="text.secondary">
                        {meaning}
                      </Typography>
                    </Box>
                  ))}
                </Stack>
              </Section>
            )}

            <Divider sx={{ my: 2 }} />
            <Typography variant="caption" color="text.secondary" component="div">
              Written by the portal's built-in Trellix guide from this event's threat name, type, action and
              severity. It is general guidance, not a malware analysis: confirm in the Trellix console before
              acting.
            </Typography>
          </>
        )}
      </Box>
    </Drawer>
  );
}

export default ThreatExplainerDrawer;
