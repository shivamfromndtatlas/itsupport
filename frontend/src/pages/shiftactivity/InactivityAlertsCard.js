import React, { useCallback, useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Alert, Box, Button, Card, Chip, IconButton, Tooltip, Typography } from '@mui/material';
import PowerOffIcon from '@mui/icons-material/PowerSettingsNew';
import KeyboardIcon from '@mui/icons-material/KeyboardAltOutlined';
import DoneIcon from '@mui/icons-material/Done';
import ArrowForwardIcon from '@mui/icons-material/ArrowForward';
import api from '../../api/axios';
import { formatInstant, formatMinutes } from '../organisations/shiftTime';

const POLL_MS = 60 * 1000;

function minutesSince(iso, now) {
  return (now - new Date(iso).getTime()) / 60000;
}

// Open shift-inactivity alerts from SureMDM. Each poll also lets the server
// start its (throttled, ~5 minute) SureMDM check.
function InactivityAlertsCard() {
  const navigate = useNavigate();
  const [state, setState] = useState({ loaded: false, configured: true, alerts: [], lastChecked: null, threshold: 30 });
  const [error, setError] = useState('');
  const [now, setNow] = useState(Date.now());

  const load = useCallback(async () => {
    try {
      const { data } = await api.get('/integrations/shift-activity/alerts/');
      setState({
        loaded: true,
        configured: data.configured,
        alerts: data.results || [],
        lastChecked: data.last_checked_at,
        threshold: data.threshold_minutes,
      });
      setError('');
    } catch {
      setError('Could not load inactivity alerts.');
    }
    setNow(Date.now());
  }, []);

  useEffect(() => {
    load();
    const timer = setInterval(load, POLL_MS);
    return () => clearInterval(timer);
  }, [load]);

  const acknowledge = async (id) => {
    try {
      await api.post(`/integrations/shift-activity/${id}/acknowledge/`);
      load();
    } catch {
      setError('Could not dismiss the alert.');
    }
  };

  if (!state.loaded && !error) return null;
  if (!state.configured) return null;

  const active = state.alerts.filter((a) => !a.acknowledged_at);
  const acknowledged = state.alerts.filter((a) => a.acknowledged_at);
  const lastChecked = formatInstant(state.lastChecked);

  return (
    <Card
      sx={{
        p: 2.5,
        mb: 2.5,
        borderLeft: '4px solid',
        borderLeftColor: active.length ? 'error.main' : 'success.main',
      }}
    >
      <Box sx={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', gap: 1, mb: active.length || acknowledged.length ? 1.5 : 0 }}>
        <Box>
          <Typography sx={{ fontWeight: 700, fontSize: 15 }}>
            Shift inactivity alerts
            {active.length > 0 && <Chip label={active.length} color="error" size="small" sx={{ ml: 1, height: 20 }} />}
          </Typography>
          <Typography color="text.secondary" sx={{ fontSize: 12.5, mt: 0.25 }}>
            {active.length || acknowledged.length
              ? `Devices offline, or online with no keyboard or mouse input, for ${state.threshold}+ minutes during the employee's shift.`
              : `No one on shift has been inactive for ${state.threshold}+ minutes.`}
            {lastChecked && ` Last checked ${lastChecked.ist}.`}
          </Typography>
        </Box>
        <Button
          size="small"
          endIcon={<ArrowForwardIcon sx={{ fontSize: 16 }} />}
          onClick={() => navigate('/shift-activity')}
          sx={{ flexShrink: 0, px: 1 }}
        >
          Activity report
        </Button>
      </Box>

      {error && <Alert severity="warning" sx={{ mb: 1 }}>{error}</Alert>}

      {[...active, ...acknowledged].map((alert) => {
        const since = formatInstant(alert.inactive_since);
        const dismissed = Boolean(alert.acknowledged_at);
        const idle = alert.reason === 'idle';
        const ReasonIcon = idle ? KeyboardIcon : PowerOffIcon;
        return (
          <Box
            key={alert.id}
            sx={{
              display: 'flex',
              alignItems: 'center',
              gap: 1.5,
              py: 1,
              borderTop: '1px solid',
              borderColor: 'divider',
              opacity: dismissed ? 0.6 : 1,
            }}
          >
            <Tooltip title={idle ? 'Online, but no keyboard or mouse input' : 'Device offline'}>
              <ReasonIcon sx={{ color: dismissed ? 'text.disabled' : 'error.main', fontSize: 20 }} />
            </Tooltip>
            <Box sx={{ flex: 1, minWidth: 0 }}>
              <Typography sx={{ fontSize: 14 }}>
                <strong>{alert.employee_name}</strong> is inactive since <strong>{since?.ist}</strong>
                <Typography component="span" color="text.secondary" sx={{ fontSize: 13 }}> ({since?.eastern})</Typography>
              </Typography>
              <Typography color="text.secondary" sx={{ fontSize: 12 }}>
                {alert.shift_name}
                {alert.device_names ? ` · ${alert.device_names}` : ''}
                {` · ${idle ? 'no input for' : 'offline'} ${formatMinutes(minutesSince(alert.inactive_since, now))}`}
                {dismissed && alert.acknowledged_by_name ? ` · dismissed by ${alert.acknowledged_by_name}` : ''}
              </Typography>
            </Box>
            {!dismissed && (
              <Tooltip title="Dismiss (stays in the report)">
                <IconButton size="small" onClick={() => acknowledge(alert.id)}>
                  <DoneIcon fontSize="small" />
                </IconButton>
              </Tooltip>
            )}
          </Box>
        );
      })}
    </Card>
  );
}

export default InactivityAlertsCard;
