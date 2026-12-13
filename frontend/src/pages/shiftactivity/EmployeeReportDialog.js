import React, { useEffect, useMemo, useState } from 'react';
import {
  Alert,
  Box,
  Button,
  Chip,
  CircularProgress,
  Dialog,
  DialogContent,
  DialogTitle,
  FormControlLabel,
  Grid,
  IconButton,
  Paper,
  Stack,
  Switch,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Typography,
} from '@mui/material';
import CloseIcon from '@mui/icons-material/Close';
import GridOnIcon from '@mui/icons-material/GridOn';
import PictureAsPdfIcon from '@mui/icons-material/PictureAsPdf';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip as ChartTooltip,
  XAxis,
  YAxis,
} from 'recharts';
import api from '../../api/axios';

const STATUS_COLORS = {
  completed: 'success',
  incomplete: 'error',
  no_device: 'warning',
  day_off: 'default',
  no_data: 'default',
};

const CHART_COLORS = { active: '#16a34a', inactive: '#f59e0b', outside: '#0ea5e9' };

// 142.5 h -> "142h 30m"; 48 -> "48m".
export function hm(minutes) {
  const total = Math.round(minutes || 0);
  const h = Math.floor(total / 60);
  const m = total % 60;
  if (!h) return `${m}m`;
  return m ? `${h}h ${m}m` : `${h}h`;
}

function pctColor(value) {
  if (value === null || value === undefined) return 'default';
  if (value >= 85) return 'success';
  return value >= 70 ? 'warning' : 'error';
}

function Stat({ label, value, sub, color }) {
  return (
    <Paper variant="outlined" sx={{ p: 1.5, height: '100%', borderRadius: 2 }}>
      <Typography variant="caption" color="text.secondary" display="block">{label}</Typography>
      <Typography variant="h6" fontWeight={700} color={color ? `${color}.main` : 'text.primary'} sx={{ lineHeight: 1.3 }}>
        {value}
      </Typography>
      {sub && <Typography variant="caption" color="text.secondary">{sub}</Typography>}
    </Paper>
  );
}

function Lines({ items }) {
  if (!items.length) return <Typography variant="body2" color="text.disabled">—</Typography>;
  return (
    <Box>
      {items.map((text, i) => (
        // eslint-disable-next-line react/no-array-index-key
        <Typography key={i} variant="body2" sx={{ whiteSpace: 'nowrap' }}>{text}</Typography>
      ))}
    </Box>
  );
}

function breakLines(day) {
  if (day.stretches.length) {
    return day.stretches.map((s) => `${s.from} – ${s.to} (${hm(s.minutes)}, ${s.reason})`);
  }
  if (day.stretch_count) return [`${day.stretch_count} break(s), longest ${hm(day.longest_stretch_minutes)}`];
  return [];
}

function outsideLines(day) {
  if (!day.outside_active_minutes) return [];
  const head = day.status === 'day_off'
    ? `${hm(day.outside_active_minutes)} on a non-shift day`
    : `${hm(day.outside_active_minutes)} (before ${hm(day.outside_before_minutes)}, after ${hm(day.outside_after_minutes)})`;
  return [head, ...day.outside_periods.map((p) => `${p.from} – ${p.to} (${hm(p.minutes)}, ${p.part})`)];
}

/**
 * The detailed day-by-day report of one employee, shown in the page.
 * `query` holds the period and filters (URLSearchParams string) with one employee.
 */
function EmployeeReportDialog({ open, query, fallbackName, onClose, onDownload, busy }) {
  const [report, setReport] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [onlyShiftDays, setOnlyShiftDays] = useState(false);

  useEffect(() => {
    if (!open || !query) return undefined;
    let cancelled = false;
    setLoading(true);
    setError('');
    setReport(null);
    const params = new URLSearchParams(query);
    params.set('file', 'json');
    api.get(`/integrations/shift-activity/employee-report/?${params}`)
      .then(({ data }) => { if (!cancelled) setReport(data.results[0] || null); })
      .catch((err) => { if (!cancelled) setError(err?.response?.data?.detail || 'Could not load the report.'); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [open, query]);

  const days = useMemo(() => {
    if (!report) return [];
    const rows = [...report.days].reverse();
    return onlyShiftDays ? rows.filter((d) => d.status !== 'no_data' && (d.status !== 'day_off' || d.outside_active_minutes)) : rows;
  }, [report, onlyShiftDays]);

  const employee = report?.employee;
  const totals = report?.totals;
  const word = totals?.idle_tracking ? 'Active' : 'Online';

  return (
    <Dialog open={open} onClose={onClose} fullWidth maxWidth="xl" scroll="paper">
      <DialogTitle sx={{ pr: 7 }}>
        <Typography variant="h6" component="span" fontWeight={700}>
          {employee?.full_name || fallbackName || 'Employee report'}
        </Typography>
        {report && (
          <Typography variant="body2" color="text.secondary">
            Detailed shift activity — {report.period.label}
            {report.period.label !== report.period.duration ? ` (${report.period.duration})` : ''}
          </Typography>
        )}
        <IconButton onClick={onClose} sx={{ position: 'absolute', right: 12, top: 12 }} aria-label="Close">
          <CloseIcon />
        </IconButton>
      </DialogTitle>
      <DialogContent dividers>
        {loading && (
          <Box sx={{ py: 8, textAlign: 'center' }}><CircularProgress /></Box>
        )}
        {error && <Alert severity="error">{error}</Alert>}
        {report && (
          <Stack spacing={2.5}>
            <Stack direction={{ xs: 'column', md: 'row' }} spacing={2} justifyContent="space-between" alignItems={{ md: 'flex-start' }}>
              <Grid container spacing={1.5} sx={{ flex: 1 }}>
                {[
                  ['Alias', employee.alias_name],
                  ['Employee ID', employee.employee_id || '—'],
                  ['Core process', employee.core_process],
                  ['Shift', employee.shift],
                  ['Report generated', report.generated_at],
                ].map(([label, value]) => (
                  <Grid item xs={12} sm={6} lg={label === 'Shift' ? 4 : 2} key={label}>
                    <Typography variant="caption" color="text.secondary" display="block">{label}</Typography>
                    <Typography variant="body2" fontWeight={600}>{value}</Typography>
                  </Grid>
                ))}
              </Grid>
              <Stack direction="row" spacing={1} flexShrink={0}>
                <Button size="small" variant="outlined" color="error" startIcon={<PictureAsPdfIcon />} disabled={Boolean(busy)} onClick={() => onDownload('pdf')}>
                  {busy === 'pdf' ? 'Preparing…' : 'PDF'}
                </Button>
                <Button size="small" variant="outlined" color="success" startIcon={<GridOnIcon />} disabled={Boolean(busy)} onClick={() => onDownload('xlsx')}>
                  {busy === 'xlsx' ? 'Preparing…' : 'Excel'}
                </Button>
              </Stack>
            </Stack>

            <Grid container spacing={1.5}>
              <Grid item xs={6} sm={4} md={2}>
                <Stat label="Shift days" value={totals.shift_days} sub={`${totals.tracked_days} tracked`} />
              </Grid>
              <Grid item xs={6} sm={4} md={2}>
                <Stat label="Completed / Incomplete" value={`${totals.completed} / ${totals.incomplete}`} sub={`needs ${report.required_active_hours}h active`} />
              </Grid>
              <Grid item xs={6} sm={4} md={2}>
                <Stat label="Active time" value={hm(totals.active_minutes)} sub={`${totals.active_pct}% of ${hm(totals.shift_minutes)}`} color={pctColor(totals.active_pct) === 'default' ? undefined : pctColor(totals.active_pct)} />
              </Grid>
              <Grid item xs={6} sm={4} md={2}>
                <Stat label="Inactive time" value={hm(totals.inactive_minutes)} sub={`offline ${hm(totals.offline_minutes)} · idle ${hm(totals.idle_minutes)}`} />
              </Grid>
              <Grid item xs={6} sm={4} md={2}>
                <Stat label="Avg active / shift" value={hm(totals.avg_active_minutes)} sub={`${totals.stretch_count} breaks, longest ${hm(totals.longest_stretch_minutes)}`} />
              </Grid>
              <Grid item xs={6} sm={4} md={2}>
                <Stat label="Outside shift" value={hm(totals.outside_active_minutes)} sub={`${totals.days_worked_outside} day(s) · ${totals.alerts} alert(s)`} />
              </Grid>
            </Grid>

            <Paper variant="outlined" sx={{ p: 2, borderRadius: 2 }}>
              <Typography variant="subtitle2" fontWeight={700} sx={{ mb: 0.5 }}>Summary</Typography>
              {report.summary.map((line) => (
                <Typography key={line} variant="body2" sx={{ mb: 0.5 }}>{line}</Typography>
              ))}
            </Paper>

            {report.chart.buckets.length > 0 && (
              <Paper variant="outlined" sx={{ p: 2, borderRadius: 2 }}>
                <Typography variant="subtitle2" fontWeight={700}>
                  Hours per {report.chart.unit}
                </Typography>
                <Box sx={{ height: 260 }}>
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={report.chart.buckets} margin={{ top: 10, right: 8, left: -16, bottom: 0 }}>
                      <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#e2e8f0" />
                      <XAxis dataKey="label" tick={{ fontSize: 11 }} interval="preserveStartEnd" />
                      <YAxis tick={{ fontSize: 11 }} unit="h" />
                      <ChartTooltip formatter={(v, name) => [hm(v * 60), name]} />
                      <Legend iconType="square" iconSize={9} wrapperStyle={{ fontSize: 12 }} />
                      <Bar dataKey="active_hours" name="Active in shift" stackId="shift" fill={CHART_COLORS.active} />
                      <Bar dataKey="inactive_hours" name="Inactive in shift" stackId="shift" fill={CHART_COLORS.inactive} />
                      <Bar dataKey="outside_hours" name={`${word} outside shift`} fill={CHART_COLORS.outside} />
                    </BarChart>
                  </ResponsiveContainer>
                </Box>
              </Paper>
            )}

            <Box>
              <Stack direction="row" justifyContent="space-between" alignItems="center" sx={{ mb: 1 }}>
                <Typography variant="subtitle1" fontWeight={700}>Day by day</Typography>
                <FormControlLabel
                  control={<Switch size="small" checked={onlyShiftDays} onChange={(e) => setOnlyShiftDays(e.target.checked)} />}
                  label={<Typography variant="body2">Hide days with no activity</Typography>}
                />
              </Stack>
              <TableContainer component={Paper} variant="outlined" sx={{ borderRadius: 2, maxHeight: 560 }}>
                <Table size="small" stickyHeader>
                  <TableHead>
                    <TableRow>
                      {['Date', 'Status', 'Shift', 'Active', 'Inactive', 'Active %', 'Inactive breaks', 'Outside shift', 'Alerts'].map((h) => (
                        <TableCell key={h} sx={{ fontWeight: 700, whiteSpace: 'nowrap' }}>{h}</TableCell>
                      ))}
                    </TableRow>
                  </TableHead>
                  <TableBody>
                    {days.map((day) => {
                      const tracked = day.status === 'completed' || day.status === 'incomplete';
                      const muted = day.status === 'no_data' || (day.status === 'day_off' && !day.outside_active_minutes);
                      return (
                        <TableRow key={day.date} sx={{ verticalAlign: 'top', opacity: muted ? 0.55 : 1 }}>
                          <TableCell sx={{ whiteSpace: 'nowrap' }}>
                            <Typography variant="body2" fontWeight={600}>{day.date_text}</Typography>
                            <Typography variant="caption" color="text.secondary">{day.weekday}</Typography>
                          </TableCell>
                          <TableCell>
                            <Chip size="small" label={day.status_label} color={STATUS_COLORS[day.status] || 'default'} variant={tracked ? 'filled' : 'outlined'} />
                          </TableCell>
                          <TableCell sx={{ whiteSpace: 'nowrap' }}>{day.shift || '—'}</TableCell>
                          <TableCell>{tracked ? hm(day.active_minutes) : '—'}</TableCell>
                          <TableCell sx={{ whiteSpace: 'nowrap' }}>
                            {tracked ? (
                              <>
                                <Typography variant="body2">{hm(day.inactive_minutes)}</Typography>
                                <Typography variant="caption" color="text.secondary">
                                  offline {hm(day.offline_minutes)}{day.idle_tracking ? ` · idle ${hm(day.idle_minutes)}` : ''}
                                </Typography>
                              </>
                            ) : '—'}
                          </TableCell>
                          <TableCell>
                            {day.active_pct === null ? '—' : (
                              <Chip size="small" variant="outlined" label={`${day.active_pct}%`} color={pctColor(day.active_pct)} />
                            )}
                          </TableCell>
                          <TableCell><Lines items={breakLines(day)} /></TableCell>
                          <TableCell><Lines items={outsideLines(day)} /></TableCell>
                          <TableCell>{day.alerts || '—'}</TableCell>
                        </TableRow>
                      );
                    })}
                  </TableBody>
                </Table>
              </TableContainer>
            </Box>

            {report.alerts.length > 0 && (
              <Box>
                <Typography variant="subtitle1" fontWeight={700} sx={{ mb: 1 }}>Inactivity alerts</Typography>
                <TableContainer component={Paper} variant="outlined" sx={{ borderRadius: 2 }}>
                  <Table size="small">
                    <TableHead>
                      <TableRow>
                        {['Date', 'Reason', 'From', 'To', 'Duration', 'Ended by'].map((h) => (
                          <TableCell key={h} sx={{ fontWeight: 700 }}>{h}</TableCell>
                        ))}
                      </TableRow>
                    </TableHead>
                    <TableBody>
                      {report.alerts.map((a, i) => (
                        // eslint-disable-next-line react/no-array-index-key
                        <TableRow key={i}>
                          <TableCell>{a.date}</TableCell>
                          <TableCell>{a.reason}</TableCell>
                          <TableCell>{a.from}</TableCell>
                          <TableCell>{a.to}</TableCell>
                          <TableCell>{hm(a.minutes)}</TableCell>
                          <TableCell>{a.ended_by}</TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </TableContainer>
              </Box>
            )}
          </Stack>
        )}
      </DialogContent>
    </Dialog>
  );
}

export default EmployeeReportDialog;
