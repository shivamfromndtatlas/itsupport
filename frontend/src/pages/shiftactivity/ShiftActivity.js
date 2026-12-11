import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Alert, Box, Chip, MenuItem, Paper, Stack, TextField, Tooltip, Typography } from '@mui/material';
import DataTable from '../../components/common/DataTable';
import EmployeeLink from '../../components/common/EmployeeLink';
import api from '../../api/axios';
import { describeShift, formatInstant, formatMinutes } from '../organisations/shiftTime';
import InactivityAlertsCard from './InactivityAlertsCard';

const STATUS_META = {
  active: { label: 'Active', color: 'success' },
  offline: { label: 'Offline', color: 'warning' },
  inactive: { label: 'Inactive', color: 'error' },
  completed: { label: 'Shift completed', color: 'default' },
  upcoming: { label: 'Shift not started', color: 'default' },
  no_device: { label: 'No MDM device', color: 'default' },
  log_unavailable: { label: 'Log unavailable', color: 'warning' },
};

function todayIst() {
  // en-CA formats as YYYY-MM-DD.
  return new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Kolkata' }).format(new Date());
}

function periodLabel(period) {
  const start = formatInstant(period.start);
  const end = formatInstant(period.end);
  const endText = period.ongoing ? 'now' : end?.ist.replace(' IST', '');
  return `${start?.ist.replace(' IST', '')} – ${endText} (${formatMinutes(period.minutes)})`;
}

function ShiftActivity() {
  const [date, setDate] = useState(todayIst());
  const [shiftFilter, setShiftFilter] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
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
    shift_name: row.shift.name,
    device_text: row.devices.map((d) => d.name || d.serial_number).join(', '),
    status_label: STATUS_META[row.status]?.label || row.status,
    inactive_count: row.inactive_periods.length,
  })), [report]);

  const shiftNames = useMemo(() => [...new Set(allRows.map((r) => r.shift_name))].sort(), [allRows]);
  const rows = allRows.filter((r) => (!shiftFilter || r.shift_name === shiftFilter) && (!statusFilter || r.status === statusFilter));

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
            <Chip label={meta.label} color={meta.color} size="small" />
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
      headerName: 'Online',
      width: 95,
      renderCell: ({ row }) => (row.tracked_minutes ? formatMinutes(row.online_minutes) : '—'),
    },
    {
      field: 'offline_minutes',
      headerName: 'Offline',
      width: 95,
      renderCell: ({ row }) => (row.tracked_minutes ? formatMinutes(row.offline_minutes) : '—'),
    },
    {
      field: 'inactive_count',
      headerName: `Inactive ${report?.threshold_minutes || 30}+ min (IST)`,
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
  ];

  return (
    <Box>
      <Box sx={{ mb: 2.5 }}>
        <Typography variant="h5" fontWeight={700}>Shift Activity</Typography>
        <Typography variant="body2" color="text.secondary">
          Device activity from SureMDM for employees with an assigned shift, tracked only within their shift.
          "Inactive" means the device was offline (asleep, shut down or disconnected) — SureMDM does not
          report keyboard or mouse idle time.
        </Typography>
      </Box>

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
          Overnight shifts are listed under the date they start.
        </Typography>
      </Paper>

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
    </Box>
  );
}

export default ShiftActivity;
