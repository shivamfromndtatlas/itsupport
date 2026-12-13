import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Alert, Box, Chip, MenuItem, Paper, Stack, Tab, Tabs, TextField, Tooltip, Typography } from '@mui/material';
import DataTable from '../../components/common/DataTable';
import EmployeeLink from '../../components/common/EmployeeLink';
import api from '../../api/axios';
import { describeShift, describeWeekdays, formatInstant, formatMinutes } from '../organisations/shiftTime';
import InactivityAlertsCard from './InactivityAlertsCard';
import ShiftReports from './ShiftReports';

const STATUS_META = {
  active: { label: 'Active', color: 'success' },
  offline: { label: 'Offline', color: 'warning' },
  inactive: { label: 'Inactive (offline)', color: 'error' },
  idle: { label: 'Inactive (idle)', color: 'error' },
  completed: { label: 'Shift Completed', color: 'success' },
  incomplete: { label: 'Shift Incomplete', color: 'error' },
  upcoming: { label: 'Shift not started', color: 'default' },
  no_device: { label: 'No MDM device', color: 'default' },
  log_unavailable: { label: 'Log unavailable', color: 'warning' },
  day_off: { label: 'Not a shift day', color: 'default' },
};

function todayIst() {
  // en-CA formats as YYYY-MM-DD.
  return new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Kolkata' }).format(new Date());
}

const PART_LABELS = { before: 'before shift', after: 'after shift', day_off: 'non-shift day' };

function outsideStretchLabel(period) {
  const start = formatInstant(period.start)?.ist.replace(' IST', '');
  const end = period.ongoing ? 'now' : formatInstant(period.end)?.ist.replace(' IST', '');
  return `${start} – ${end} (${formatMinutes(period.minutes)}, ${PART_LABELS[period.part] || period.part})`;
}

const REASON_LABELS = {
  offline: 'offline',
  idle: 'idle',
  offline_and_idle: 'idle, then offline',
};

function periodLabel(period) {
  const start = formatInstant(period.start);
  const end = formatInstant(period.end);
  const endText = period.ongoing ? 'now' : end?.ist.replace(' IST', '');
  const reason = REASON_LABELS[period.reason] ? `, ${REASON_LABELS[period.reason]}` : '';
  return `${start?.ist.replace(' IST', '')} – ${endText} (${formatMinutes(period.minutes)}${reason})`;
}

function ShiftActivity() {
  const [tab, setTab] = useState('daily');
  const [date, setDate] = useState(todayIst());
  const [shiftFilter, setShiftFilter] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [outsideOnly, setOutsideOnly] = useState(false);
  const [report, setReport] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const { data } = await api.get('/integrations/shift-activity/report/', { params: { date } });
      setReport(data);
    } catch (err) {
      setReport(null);
      setError(err?.response?.data?.detail || 'Could not load the shift activity report.');
    } finally {
      setLoading(false);
    }
  }, [date]);

  useEffect(() => {
    load();
  }, [load]);

  const allRows = useMemo(() => (report?.results || []).map((row) => ({
    ...row,
    id: row.employee.id,
    employee_name: row.employee.full_name,
    employee_code: row.employee.employee_id,
    alias_name: row.employee.alias_name || '',
    shift_name: row.shift.name,
    device_text: row.devices.map((d) => d.name || d.serial_number).join(', '),
    status_label: STATUS_META[row.status]?.label || row.status,
    inactive_count: row.inactive_periods.length,
    outside_active: row.outside ? row.outside.active_minutes : -1,
  })), [report]);

  const shiftNames = useMemo(() => [...new Set(allRows.map((r) => r.shift_name))].sort(), [allRows]);
  const rows = allRows.filter((r) => (!shiftFilter || r.shift_name === shiftFilter)
    && (!statusFilter || r.status === statusFilter)
    && (!outsideOnly || r.worked_outside));
  const workedOutsideCount = allRows.filter((r) => r.worked_outside).length;

  const counts = useMemo(() => {
    const out = {};
    allRows.forEach((r) => { out[r.status] = (out[r.status] || 0) + 1; });
    return out;
  }, [allRows]);

  const columns = [
    {
      field: 'employee_name',
      headerName: 'Employee',
      flex: 1.1,
      minWidth: 170,
      renderCell: ({ row }) => (
        <Box sx={{ py: 1 }}>
          <EmployeeLink employeeId={row.employee.id}>{row.employee_name}</EmployeeLink>
          <Typography variant="caption" color="text.secondary" display="block">{row.employee_code}</Typography>
        </Box>
      ),
    },
    {
      field: 'alias_name',
      headerName: 'Alias Name',
      flex: 0.8,
      minWidth: 130,
      renderCell: ({ row }) => row.alias_name || '—',
    },
    {
      field: 'shift_name',
      headerName: 'Shift',
      flex: 1.1,
      minWidth: 190,
      renderCell: ({ row }) => {
        const times = describeShift(row.shift.start_time_ist, row.shift.end_time_ist);
        return (
          <Box sx={{ py: 1 }}>
            <Typography variant="body2" fontWeight={600}>{row.shift_name}</Typography>
            <Typography variant="caption" display="block">{times?.ist}</Typography>
            <Typography variant="caption" color="text.secondary" display="block">{times?.eastern}</Typography>
            <Typography variant="caption" color="text.secondary" display="block">{describeWeekdays(row.shift.weekdays)}</Typography>
          </Box>
        );
      },
    },
    { field: 'device_text', headerName: 'Device', flex: 0.9, minWidth: 140 },
    {
      field: 'status_label',
      headerName: 'Status',
      flex: 1,
      minWidth: 170,
      renderCell: ({ row }) => {
        const meta = STATUS_META[row.status] || { label: row.status, color: 'default' };
        const since = formatInstant(row.inactive_since);
        return (
          <Box sx={{ py: 1 }}>
            {row.status === 'completed' || row.status === 'incomplete' ? (
              <Tooltip title={`${formatMinutes(row.active_minutes)} active — ${report?.required_active_hours || 8}+ active hours completes the shift`}>
                <Chip label={meta.label} color={meta.color} size="small" />
              </Tooltip>
            ) : (
              <Chip label={meta.label} color={meta.color} size="small" />
            )}
            {since && (
              <Typography variant="caption" color="text.secondary" display="block" sx={{ mt: 0.5 }}>
                since {since.ist} ({since.eastern})
              </Typography>
            )}
          </Box>
        );
      },
    },
    {
      field: 'online_minutes',
      headerName: 'Active',
      width: 95,
      renderCell: ({ row }) => (row.tracked_minutes ? formatMinutes(row.online_minutes) : '—'),
    },
    {
      field: 'offline_minutes',
      headerName: 'Inactive',
      width: 95,
      renderCell: ({ row }) => (row.tracked_minutes ? formatMinutes(row.offline_minutes) : '—'),
    },
    {
      field: 'idle_minutes',
      headerName: 'Idle',
      width: 95,
      renderCell: ({ row }) => {
        if (!row.tracked_minutes) return '—';
        if (!row.idle_tracking) {
          return (
            <Tooltip title="No keyboard/mouse readings from this employee's device for this shift (idle reporter not installed or not reporting).">
              <Typography variant="body2" color="text.disabled">n/a</Typography>
            </Tooltip>
          );
        }
        return formatMinutes(row.idle_minutes);
      },
    },
    {
      field: 'inactive_count',
      headerName: 'Inactive Break Up',
      description: `Stretches of ${report?.threshold_minutes || 30}+ minutes inactive in the shift, times in IST`,
      flex: 1.4,
      minWidth: 230,
      renderCell: ({ row }) => (
        row.inactive_periods.length ? (
          <Box sx={{ py: 1 }}>
            {row.inactive_periods.map((period) => (
              <Typography
                key={period.start}
                variant="caption"
                display="block"
                color={period.ongoing ? 'error.main' : 'text.primary'}
              >
                {periodLabel(period)}
              </Typography>
            ))}
          </Box>
        ) : '—'
      ),
    },
    {
      field: 'outside_active',
      headerName: 'Outside shift (IST)',
      flex: 1.4,
      minWidth: 240,
      renderCell: ({ row }) => {
        const outside = row.outside;
        if (!outside) return '—';
        const word = outside.active_measured ? 'Active' : 'Online';
        const where = row.status === 'day_off' ? 'on a non-shift day' : 'outside shift';
        return (
          <Box sx={{ py: 1 }}>
            {row.worked_outside && (
              <Chip size="small" color="info" label={row.status === 'day_off' ? 'Worked on non-shift day' : 'Worked outside shift'} sx={{ mb: 0.5 }} />
            )}
            <Typography variant="caption" display="block">
              {word} {formatMinutes(outside.active_minutes)} · inactive {formatMinutes(outside.inactive_minutes)} {where}
            </Typography>
            {row.status !== 'day_off' && outside.active_minutes > 0 && (
              <Typography variant="caption" color="text.secondary" display="block">
                Before {formatMinutes(outside.before_active_minutes)} · after {formatMinutes(outside.after_active_minutes)}
              </Typography>
            )}
            {outside.active_periods.map((period) => (
              <Typography key={period.start} variant="caption" color="text.secondary" display="block">
                {outsideStretchLabel(period)}
              </Typography>
            ))}
          </Box>
        );
      },
    },
  ];

  return (
    <Box>
      <Box sx={{ mb: 2.5 }}>
        <Typography variant="h5" fontWeight={700}>Shift Activity</Typography>
        <Typography variant="body2" color="text.secondary">
          Device activity for employees with an assigned shift, tracked only within their shift.
          "Inactive" means the device was offline (asleep, shut down or disconnected, from SureMDM) or
          idle: online but with no keyboard or mouse input. Idle time comes from the idle reporter script
          and is shown only for laptops that run it.
        </Typography>
      </Box>

      <Tabs value={tab} onChange={(e, v) => setTab(v)} sx={{ mb: 2.5, borderBottom: 1, borderColor: 'divider' }}>
        <Tab value="daily" label="Daily activity" />
        <Tab value="reports" label="Reports" />
      </Tabs>

      {tab === 'reports' ? <ShiftReports /> : (
      <>
      <InactivityAlertsCard />

      <Paper sx={{ p: 2, mb: 2.5, borderRadius: 2 }}>
        <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2} alignItems={{ sm: 'center' }}>
          <TextField
            type="date"
            label="Shift date (IST)"
            size="small"
            value={date}
            onChange={(e) => setDate(e.target.value || todayIst())}
            InputLabelProps={{ shrink: true }}
          />
          <TextField
            select
            label="Shift"
            size="small"
            value={shiftFilter}
            onChange={(e) => setShiftFilter(e.target.value)}
            sx={{ minWidth: 180 }}
          >
            <MenuItem value="">All shifts</MenuItem>
            {shiftNames.map((name) => <MenuItem key={name} value={name}>{name}</MenuItem>)}
          </TextField>
          <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap' }}>
            {workedOutsideCount > 0 && (
              <Tooltip title={outsideOnly ? 'Show all' : 'Show only employees who worked outside their shift'}>
                <Chip
                  label={`Worked outside shift: ${workedOutsideCount}`}
                  color="info"
                  variant={outsideOnly ? 'filled' : 'outlined'}
                  size="small"
                  onClick={() => setOutsideOnly(!outsideOnly)}
                />
              </Tooltip>
            )}
            {Object.entries(STATUS_META).filter(([key]) => counts[key]).map(([key, meta]) => (
              <Tooltip key={key} title={statusFilter === key ? 'Show all' : `Show only: ${meta.label}`}>
                <Chip
                  label={`${meta.label}: ${counts[key]}`}
                  color={meta.color}
                  variant={statusFilter === key ? 'filled' : 'outlined'}
                  size="small"
                  onClick={() => setStatusFilter(statusFilter === key ? '' : key)}
                />
              </Tooltip>
            ))}
          </Box>
        </Stack>
        <Typography variant="caption" color="text.secondary" display="block" sx={{ mt: 1 }}>
          A finished shift is Shift Completed with at least {report?.required_active_hours || 8} active hours, otherwise
          Shift Incomplete. Overnight shifts are listed under the date they start. "Outside shift" covers the rest of the day's 24 hours
          (half the gap to the previous and next shift on each side, e.g. 03:00–10:30 and 19:30–03:00 for a 10:30–19:30
          shift), or the whole day on a non-shift day. Without the idle reporter it shows when the device was online. Only each employee's shift days are tracked
          (Mon–Fri unless set otherwise on the employee).
        </Typography>
      </Paper>

      {report && !report.idle_tracking_configured && (
        <Alert severity="info" sx={{ mb: 2 }}>
          Keyboard and mouse idle tracking is off: only offline time is tracked. To turn it on, set
          DEVICE_ACTIVITY_TOKEN on the portal server and deploy scripts/suremdm/Install-IdleReporter.ps1
          to the laptops through SureMDM.
        </Alert>
      )}

      {error && <Alert severity="error" sx={{ mb: 2 }}>{error}</Alert>}

      <DataTable
        rows={rows}
        columns={columns}
        loading={loading}
        onRefresh={load}
        searchable
        pageSize={25}
        getRowHeight={() => 'auto'}
      />
      </>
      )}
    </Box>
  );
}

export default ShiftActivity;
