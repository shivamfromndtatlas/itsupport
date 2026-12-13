import React, { useEffect, useMemo, useState } from 'react';
import {
  Alert,
  Autocomplete,
  Box,
  Button,
  Chip,
  CircularProgress,
  Dialog,
  DialogContent,
  DialogTitle,
  Grid,
  IconButton,
  Link,
  MenuItem,
  Paper,
  Stack,
  TextField,
  ToggleButton,
  ToggleButtonGroup,
  Typography,
} from '@mui/material';
import AssessmentIcon from '@mui/icons-material/Assessment';
import GridOnIcon from '@mui/icons-material/GridOn';
import CloseIcon from '@mui/icons-material/Close';
import PictureAsPdfIcon from '@mui/icons-material/PictureAsPdf';
import DataTable from '../../components/common/DataTable';
import api from '../../api/axios';
import EmployeeReportDialog from './EmployeeReportDialog';

const GROUPS = [
  { value: 'employee', label: 'Employee' },
  { value: 'core_process', label: 'Core process' },
  { value: 'shift', label: 'Shift' },
];

const PERIODS = [
  { value: 'day', label: 'Day' },
  { value: 'week', label: 'Week' },
  { value: 'month', label: 'Month' },
  { value: 'quarter', label: 'Quarter' },
  { value: 'year', label: 'Year' },
  { value: 'custom', label: 'Custom range' },
];

function todayIst() {
  return new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Kolkata' }).format(new Date());
}

const pad = (n) => String(n).padStart(2, '0');
const hours = (value) => (value === null || value === undefined ? '—' : `${value} h`);

// The ?date= (any day inside the period) for the chosen period.
function periodDate(period, values) {
  switch (period) {
    case 'month': return `${values.month}-01`;
    case 'quarter': return `${values.year}-${pad((values.quarter - 1) * 3 + 1)}-01`;
    case 'year': return `${values.year}-01-01`;
    default: return values.day;
  }
}

// A copy of `base` (query string) with each key in `changes` replaced; null removes the key.
function withParams(base, changes) {
  const query = new URLSearchParams(base);
  Object.entries(changes).forEach(([key, value]) => {
    query.delete(key);
    if (value !== null && value !== undefined) query.append(key, value);
  });
  return query.toString();
}

async function saveFile(endpoint, query, file) {
  const params = new URLSearchParams(query);
  params.set('file', file);
  const res = await api.get(`/integrations/shift-activity/${endpoint}/?${params}`, { responseType: 'blob' });
  const match = /filename="([^"]+)"/.exec(res.headers['content-disposition'] || '');
  const url = window.URL.createObjectURL(new Blob([res.data], { type: res.headers['content-type'] }));
  const link = document.createElement('a');
  link.href = url;
  link.download = match ? match[1] : `shift-activity-report.${file}`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.URL.revokeObjectURL(url);
}

function NameLink({ children, onClick, title }) {
  return (
    <Link component="button" type="button" underline="hover" fontWeight={600} onClick={onClick} title={title} sx={{ textAlign: 'left' }}>
      {children}
    </Link>
  );
}

async function blobErrorMessage(err, fallback) {
  const data = err?.response?.data;
  if (data instanceof Blob) {
    try {
      return JSON.parse(await data.text()).detail || fallback;
    } catch {
      return fallback;
    }
  }
  return data?.detail || fallback;
}

function ShiftReports() {
  const today = todayIst();
  const thisYear = Number(today.slice(0, 4));
  const [groupBy, setGroupBy] = useState('employee');
  const [period, setPeriod] = useState('month');
  const [values, setValues] = useState({
    day: today,
    month: today.slice(0, 7),
    quarter: Math.floor((Number(today.slice(5, 7)) - 1) / 3) + 1,
    year: thisYear,
    start: `${today.slice(0, 8)}01`,
    end: today,
  });
  const [options, setOptions] = useState({ employees: [], core_processes: [], shifts: [], first_recorded_date: null });
  const [employees, setEmployees] = useState([]);
  const [coreProcesses, setCoreProcesses] = useState([]);
  const [shifts, setShifts] = useState([]);
  const [report, setReport] = useState(null);
  // Period and filters the shown report was made with, so drill-downs match it.
  const [reportQuery, setReportQuery] = useState('');
  // Core process / shift drill-down: { kind, label, query, rows, loading, error }.
  const [drill, setDrill] = useState(null);
  // In-page detailed employee report: { query, name }.
  const [viewer, setViewer] = useState(null);
  const [viewerBusy, setViewerBusy] = useState('');
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');

  useEffect(() => {
    api.get('/integrations/shift-activity/report-options/')
      .then(({ data }) => setOptions(data))
      .catch(() => setError('Could not load the report filters.'));
  }, []);

  const years = useMemo(() => {
    const first = Number((options.first_recorded_date || today).slice(0, 4));
    const list = [];
    for (let y = thisYear; y >= Math.min(first, thisYear - 2); y -= 1) list.push(y);
    return list;
  }, [options.first_recorded_date, today, thisYear]);

  const setValue = (key) => (e) => setValues({ ...values, [key]: e.target.value });

  const params = () => {
    const query = new URLSearchParams({ group_by: groupBy, period });
    if (period === 'custom') {
      query.set('start', values.start);
      query.set('end', values.end);
    } else {
      query.set('date', periodDate(period, values));
    }
    employees.forEach((e) => query.append('employee', e.id));
    coreProcesses.forEach((c) => query.append('core_process', c.code));
    shifts.forEach((s) => query.append('shift', s));
    return query;
  };

  const generate = async () => {
    setBusy('json');
    setError('');
    try {
      const query = params().toString();
      const { data } = await api.get(`/integrations/shift-activity/generate-report/?${query}`);
      setReport(data);
      setReportQuery(query);
    } catch (err) {
      setReport(null);
      setError(err?.response?.data?.detail || 'Could not generate the report.');
    } finally {
      setBusy('');
    }
  };

  // kind: 'summary' (grouped report) or 'employee' (one detailed report per employee).
  const download = async (file, kind = 'summary') => {
    setBusy(kind === 'employee' ? `employee-${file}` : file);
    setError('');
    try {
      await saveFile(kind === 'employee' ? 'employee-report' : 'generate-report', params(), file);
    } catch (err) {
      setError(await blobErrorMessage(err, 'Could not download the report.'));
    } finally {
      setBusy('');
    }
  };

  const openEmployee = (baseQuery, id, name) => {
    setViewer({ query: withParams(baseQuery, { employee: id, group_by: null }), name });
  };

  const downloadViewer = async (file) => {
    setViewerBusy(file);
    try {
      await saveFile('employee-report', viewer.query, file);
    } catch (err) {
      setError(await blobErrorMessage(err, 'Could not download the report.'));
    } finally {
      setViewerBusy('');
    }
  };

  // Everyone in one core process or shift of the report, with their own figures.
  const openGroup = async (kind, row) => {
    const filter = kind === 'core_process'
      ? { core_process: row.key || '__none__' }
      : { shift: row.key };
    const query = withParams(reportQuery, { group_by: 'employee', ...filter });
    setDrill({ kind, label: row.label, query, rows: [], loading: true, error: '' });
    try {
      const { data } = await api.get(`/integrations/shift-activity/generate-report/?${query}`);
      setDrill((d) => (d && d.query === query ? { ...d, rows: data.groups, loading: false } : d));
    } catch (err) {
      setDrill((d) => (d && d.query === query ? { ...d, loading: false, error: err?.response?.data?.detail || 'Could not load the employees.' } : d));
    }
  };

  const groupLabel = GROUPS.find((g) => g.value === (report?.group_by || groupBy))?.label;
  const leadColumns = report?.group_by === 'employee'
    ? [
      {
        field: 'label',
        headerName: 'Employee',
        flex: 1.2,
        minWidth: 170,
        renderCell: ({ row }) => (
          <NameLink title="View detailed report" onClick={() => openEmployee(reportQuery, row.key, row.label)}>{row.label}</NameLink>
        ),
      },
      { field: 'employee_code', headerName: 'Emp ID', width: 100 },
      { field: 'core_process', headerName: 'Core process', flex: 1, minWidth: 160 },
      { field: 'shift', headerName: 'Shift', width: 130 },
    ]
    : [
      {
        field: 'label',
        headerName: groupLabel,
        flex: 1.3,
        minWidth: 190,
        renderCell: ({ row }) => (
          <NameLink title="Show employees" onClick={() => openGroup(report.group_by, row)}>{row.label}</NameLink>
        ),
      },
      { field: 'employees', headerName: 'Employees', width: 100 },
    ];
  const columns = [
    ...leadColumns,
    { field: 'shift_days', headerName: 'Shift days', width: 95 },
    { field: 'tracked_days', headerName: 'Tracked days', width: 105 },
    {
      field: 'completed_days',
      headerName: 'Completed / Incomplete',
      width: 170,
      renderCell: ({ row }) => (
        <Stack direction="row" spacing={0.5} alignItems="center" sx={{ height: '100%' }}>
          <Chip size="small" color="success" label={row.completed_days} />
          <Chip size="small" color="error" label={row.incomplete_days} />
        </Stack>
      ),
    },
    { field: 'no_device_days', headerName: 'No device', width: 90 },
    { field: 'active_hours', headerName: 'Active', width: 90, renderCell: ({ value }) => hours(value) },
    {
      field: 'active_pct',
      headerName: 'Active %',
      width: 95,
      renderCell: ({ value }) => (value === null || value === undefined ? '—' : (
        <Chip size="small" label={`${value}%`} color={value >= 85 ? 'success' : value >= 70 ? 'warning' : 'error'} variant="outlined" />
      )),
    },
    { field: 'offline_hours', headerName: 'Offline', width: 90, renderCell: ({ value }) => hours(value) },
    { field: 'idle_hours', headerName: 'Idle', width: 85, renderCell: ({ value }) => hours(value) },
    { field: 'inactive_periods', headerName: 'Inactive stretches', width: 135 },
    {
      field: 'outside_active_hours',
      headerName: 'Outside shift',
      width: 175,
      renderCell: ({ row }) => (
        <Box sx={{ lineHeight: 1.3, py: 0.75 }}>
          <Typography variant="body2">{row.outside_active_text}</Typography>
          <Typography variant="caption" color="text.secondary">
            {row.days_worked_outside} day{row.days_worked_outside === 1 ? '' : 's'}
            {row.days_off_worked ? ` · ${row.days_off_worked} non-shift` : ''}
          </Typography>
        </Box>
      ),
    },
    { field: 'alerts', headerName: 'Alerts', width: 110, valueGetter: (v, row) => row.alerts_offline + row.alerts_idle,
      renderCell: ({ row }) => `${row.alerts_offline + row.alerts_idle} (${row.alerts_idle} idle)` },
  ];

  const totals = report?.totals;
  const beforeData = report?.first_recorded_date && report.first_recorded_date > report.period.start;

  return (
    <Box>
      <Paper sx={{ p: 2.5, mb: 2.5, borderRadius: 2 }}>
        <Grid container spacing={2}>
          <Grid item xs={12} md={5}>
            <Typography variant="caption" color="text.secondary" display="block" sx={{ mb: 0.5 }}>Report by</Typography>
            <ToggleButtonGroup exclusive size="small" value={groupBy} onChange={(e, v) => v && setGroupBy(v)}>
              {GROUPS.map((g) => <ToggleButton key={g.value} value={g.value}>{g.label}</ToggleButton>)}
            </ToggleButtonGroup>
          </Grid>
          <Grid item xs={12} md={7}>
            <Typography variant="caption" color="text.secondary" display="block" sx={{ mb: 0.5 }}>Period</Typography>
            <ToggleButtonGroup exclusive size="small" value={period} onChange={(e, v) => v && setPeriod(v)} sx={{ flexWrap: 'wrap' }}>
              {PERIODS.map((p) => <ToggleButton key={p.value} value={p.value}>{p.label}</ToggleButton>)}
            </ToggleButtonGroup>
          </Grid>

          <Grid item xs={12}>
            <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2}>
              {(period === 'day' || period === 'week') && (
                <TextField
                  type="date"
                  size="small"
                  label={period === 'week' ? 'Any day in the week (Mon–Sun)' : 'Shift date'}
                  value={values.day}
                  onChange={setValue('day')}
                  InputLabelProps={{ shrink: true }}
                  sx={{ minWidth: 230 }}
                />
              )}
              {period === 'month' && (
                <TextField type="month" size="small" label="Month" value={values.month} onChange={setValue('month')} InputLabelProps={{ shrink: true }} />
              )}
              {period === 'quarter' && (
                <TextField select size="small" label="Quarter" value={values.quarter} onChange={setValue('quarter')} sx={{ minWidth: 170 }}>
                  <MenuItem value={1}>Q1 (Jan – Mar)</MenuItem>
                  <MenuItem value={2}>Q2 (Apr – Jun)</MenuItem>
                  <MenuItem value={3}>Q3 (Jul – Sep)</MenuItem>
                  <MenuItem value={4}>Q4 (Oct – Dec)</MenuItem>
                </TextField>
              )}
              {(period === 'quarter' || period === 'year') && (
                <TextField select size="small" label="Year" value={values.year} onChange={setValue('year')} sx={{ minWidth: 110 }}>
                  {years.map((y) => <MenuItem key={y} value={y}>{y}</MenuItem>)}
                </TextField>
              )}
              {period === 'custom' && (
                <>
                  <TextField type="date" size="small" label="From" value={values.start} onChange={setValue('start')} InputLabelProps={{ shrink: true }} />
                  <TextField type="date" size="small" label="To" value={values.end} onChange={setValue('end')} InputLabelProps={{ shrink: true }} />
                </>
              )}
            </Stack>
          </Grid>

          <Grid item xs={12} md={4}>
            <Autocomplete
              multiple
              size="small"
              options={options.employees}
              value={employees}
              onChange={(e, v) => setEmployees(v)}
              getOptionLabel={(o) => (o.code ? `${o.name} (${o.code})` : o.name)}
              isOptionEqualToValue={(a, b) => a.id === b.id}
              renderInput={(p) => <TextField {...p} label="Employees" placeholder={employees.length ? '' : 'All employees'} />}
            />
          </Grid>
          <Grid item xs={12} md={4}>
            <Autocomplete
              multiple
              size="small"
              options={options.core_processes}
              value={coreProcesses}
              onChange={(e, v) => setCoreProcesses(v)}
              getOptionLabel={(o) => o.name}
              isOptionEqualToValue={(a, b) => a.code === b.code}
              renderInput={(p) => <TextField {...p} label="Core processes" placeholder={coreProcesses.length ? '' : 'All core processes'} />}
            />
          </Grid>
          <Grid item xs={12} md={4}>
            <Autocomplete
              multiple
              size="small"
              options={options.shifts}
              value={shifts}
              onChange={(e, v) => setShifts(v)}
              renderInput={(p) => <TextField {...p} label="Shifts" placeholder={shifts.length ? '' : 'All shifts'} />}
            />
          </Grid>

          <Grid item xs={12}>
            <Stack direction="row" spacing={1.5} flexWrap="wrap" useFlexGap>
              <Button variant="contained" startIcon={<AssessmentIcon />} onClick={generate} disabled={Boolean(busy)}>
                {busy === 'json' ? 'Generating…' : 'Generate report'}
              </Button>
              <Button variant="outlined" color="success" startIcon={<GridOnIcon />} onClick={() => download('xlsx')} disabled={Boolean(busy)}>
                {busy === 'xlsx' ? 'Preparing…' : 'Download Excel'}
              </Button>
              <Button variant="outlined" color="error" startIcon={<PictureAsPdfIcon />} onClick={() => download('pdf')} disabled={Boolean(busy)}>
                {busy === 'pdf' ? 'Preparing…' : 'Download PDF'}
              </Button>
            </Stack>
            <Box sx={{ mt: 2, p: 1.5, borderRadius: 1.5, bgcolor: 'action.hover' }}>
              <Typography variant="subtitle2" fontWeight={700}>Individual employee reports</Typography>
              <Typography variant="caption" color="text.secondary" display="block" sx={{ mb: 1 }}>
                A separate, detailed report for each employee in the filters above: name, alias, employee ID, core
                process, shift and report duration, headline figures, charts, and active/inactive time day by day with
                every inactive break. One employee downloads as a single file; several download as a ZIP with one file
                each. With no employee chosen, everyone with recorded days in the period is included.
              </Typography>
              <Stack direction="row" spacing={1.5} flexWrap="wrap" useFlexGap>
                <Button size="small" variant="contained" color="error" startIcon={<PictureAsPdfIcon />} onClick={() => download('pdf', 'employee')} disabled={Boolean(busy)}>
                  {busy === 'employee-pdf' ? 'Preparing…' : `Employee report${employees.length === 1 ? '' : 's'} (PDF)`}
                </Button>
                <Button size="small" variant="contained" color="success" startIcon={<GridOnIcon />} onClick={() => download('xlsx', 'employee')} disabled={Boolean(busy)}>
                  {busy === 'employee-xlsx' ? 'Preparing…' : `Employee report${employees.length === 1 ? '' : 's'} (Excel)`}
                </Button>
              </Stack>
            </Box>
            <Typography variant="caption" color="text.secondary" display="block" sx={{ mt: 1 }}>
              Reports use each employee&apos;s finished shift days, recorded automatically every hour (IST dates; overnight
              shifts count on the day they start). The Excel file also has the day-by-day detail and every inactivity alert.
              {options.first_recorded_date && ` Data available from ${options.first_recorded_date}.`}
            </Typography>
          </Grid>
        </Grid>
      </Paper>

      {error && <Alert severity="error" sx={{ mb: 2 }}>{error}</Alert>}

      {report && (
        <>
          <Box sx={{ mb: 1.5 }}>
            <Typography variant="h6" fontWeight={700}>
              Shift activity by {groupLabel.toLowerCase()} — {report.period.label}
            </Typography>
            <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap sx={{ mt: 1 }}>
              <Chip size="small" label={`Employees: ${totals.employees}`} />
              <Chip size="small" label={`Tracked shift days: ${totals.tracked_days}`} />
              <Chip size="small" color="success" label={`Shift Completed: ${totals.completed_days}`} />
              <Chip size="small" color="error" label={`Shift Incomplete: ${totals.incomplete_days}`} />
              <Chip size="small" label={`Active: ${hours(totals.active_hours)}${totals.active_pct !== null ? ` (${totals.active_pct}%)` : ''}`} color="success" variant="outlined" />
              <Chip size="small" label={`Offline: ${hours(totals.offline_hours)}`} color="warning" variant="outlined" />
              <Chip size="small" label={`Idle: ${hours(totals.idle_hours)}`} color="warning" variant="outlined" />
              <Chip size="small" label={`Alerts: ${totals.alerts_offline + totals.alerts_idle}`} color="error" variant="outlined" />
              <Chip
                size="small"
                color="info"
                variant="outlined"
                label={`Outside shift: ${totals.outside_active_text} on ${totals.days_worked_outside} day${totals.days_worked_outside === 1 ? '' : 's'}`}
              />
            </Stack>
          </Box>
          {beforeData && (
            <Alert severity="info" sx={{ mb: 1.5 }}>
              Activity is recorded from {report.first_recorded_date}; days before that have no data in this report.
            </Alert>
          )}
          <DataTable
            rows={report.groups.map((g) => ({ ...g, id: g.key === '' || g.key === null ? '__none__' : g.key }))}
            getRowHeight={() => 'auto'}
            columns={columns}
            searchable
            pageSize={25}
          />
          <Typography variant="caption" color="text.secondary" display="block" sx={{ mt: 1 }}>
            {report.group_by === 'employee'
              ? 'Click an employee to view their detailed day-by-day report.'
              : `Click a ${groupLabel.toLowerCase()} to see its employees, then an employee for their detailed report.`}
          </Typography>
        </>
      )}

      <Dialog open={Boolean(drill)} onClose={() => setDrill(null)} fullWidth maxWidth="lg">
        {drill && (
          <>
            <DialogTitle sx={{ pr: 7 }}>
              <Typography variant="h6" component="span" fontWeight={700}>{drill.label}</Typography>
              <Typography variant="body2" color="text.secondary">
                Employees in this {drill.kind === 'core_process' ? 'core process' : 'shift'} — {report?.period.label}. Click a name for the detailed report.
              </Typography>
              <IconButton onClick={() => setDrill(null)} sx={{ position: 'absolute', right: 12, top: 12 }} aria-label="Close">
                <CloseIcon />
              </IconButton>
            </DialogTitle>
            <DialogContent dividers>
              {drill.loading && <Box sx={{ py: 6, textAlign: 'center' }}><CircularProgress /></Box>}
              {drill.error && <Alert severity="error">{drill.error}</Alert>}
              {!drill.loading && !drill.error && (
                <DataTable
                  rows={drill.rows.map((g) => ({ ...g, id: g.key }))}
                  getRowHeight={() => 'auto'}
                  columns={[
                    {
                      field: 'label',
                      headerName: 'Employee',
                      flex: 1.2,
                      minWidth: 170,
                      renderCell: ({ row }) => (
                        <NameLink title="View detailed report" onClick={() => openEmployee(drill.query, row.key, row.label)}>{row.label}</NameLink>
                      ),
                    },
                    { field: 'employee_code', headerName: 'Emp ID', width: 100 },
                    ...(drill.kind === 'core_process'
                      ? [{ field: 'shift', headerName: 'Shift', width: 130 }]
                      : [{ field: 'core_process', headerName: 'Core process', flex: 1, minWidth: 150 }]),
                    ...columns.filter((c) => !['label', 'employee_code', 'core_process', 'shift', 'employees'].includes(c.field)),
                  ]}
                  searchable
                  pageSize={25}
                />
              )}
            </DialogContent>
          </>
        )}
      </Dialog>

      <EmployeeReportDialog
        open={Boolean(viewer)}
        query={viewer?.query}
        fallbackName={viewer?.name}
        onClose={() => setViewer(null)}
        onDownload={downloadViewer}
        busy={viewerBusy}
      />
    </Box>
  );
}

export default ShiftReports;
