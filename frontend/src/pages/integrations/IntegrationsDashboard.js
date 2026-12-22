import React, { useCallback, useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Alert,
  Box,
  Button,
  Card,
  CardActionArea,
  Chip,
  Grid,
  LinearProgress,
  Skeleton,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  Tooltip as MuiTooltip,
  Typography,
} from '@mui/material';
import RefreshIcon from '@mui/icons-material/Refresh';
import SettingsIcon from '@mui/icons-material/Settings';
import CheckCircleIcon from '@mui/icons-material/CheckCircle';
import ErrorIcon from '@mui/icons-material/Error';
import RemoveCircleOutlineIcon from '@mui/icons-material/RemoveCircleOutlineOutlined';
import {
  Bar, BarChart, CartesianGrid, Cell, LabelList, Legend, Pie, PieChart,
  ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts';
import api from '../../api/axios';

// Same validated categorical order as the inventory dashboard: assigned by
// position within one chart's fixed category list, folded to "Other" past 6.
const CATEGORICAL_COLORS = ['#4F46E5', '#10B981', '#F59E0B', '#EF4444', '#7C3AED', '#0EA5E9'];
const OTHER_COLOR = '#94A3B8';
// Magnitude bars (one series, categories on the axis) use one hue.
const SEQUENTIAL_HUE = '#4F46E5';
const GRID = '#F1F5F9';
const AXIS_TICK = { fontSize: 11, fill: '#64748B' };

// Reserved state colours, always shown with their label.
const STATUS_COLORS = {
  Active: '#10B981',
  'Expiring in 90 days': '#F59E0B',
  Expired: '#EF4444',
  Online: '#10B981',
  Offline: '#94A3B8',
};

// Seat segments, matching the inventory dashboard's device breakdown.
const SEAT_SEGMENTS = [
  { key: 'issued', label: 'Issued', color: '#4F46E5', hint: 'Devices issued to an employee' },
  { key: 'not_issued', label: 'Not issued', color: '#F59E0B', hint: 'In the asset register but in stock, under repair or retired' },
  { key: 'not_in_register', label: 'Not in register', color: '#94A3B8', hint: 'No asset in the portal has this tag or serial number' },
  { key: 'duplicate', label: 'Duplicate', color: '#EF4444', hint: 'Extra enrolments of a device already counted, each using a seat' },
];

// Where each app is managed: a tab of the Integrations page, or its own page.
const MANAGE_PATH = {
  suremdm: '/integrations?tab=suremdm',
  trellix: '/integrations?tab=trellix',
  teamviewer: '/integrations?tab=teamviewer',
  synthesia: '/integrations?tab=synthesia',
  warranty: '/inventory/warranty',
  google_workspace: '/google-workspace',
};

const fmt = (value) => (value === null || value === undefined ? '--' : Number(value).toLocaleString());
const fmtDate = (value) => (value ? new Date(`${String(value).slice(0, 10)}T00:00:00`).toLocaleDateString() : '--');
const shortDay = (iso) => new Date(`${iso}T00:00:00`).toLocaleDateString(undefined, { day: 'numeric', month: 'short' });
const shortMonth = (key) => new Date(`${key}-01T00:00:00`).toLocaleDateString(undefined, { month: 'short', year: '2-digit' });
const truncate = (text, size = 22) => (String(text).length > size ? `${String(text).slice(0, size)}…` : text);
const total = (items = []) => items.reduce((sum, item) => sum + (item.count || 0), 0);

function ChartTooltip({ active, payload, label, valueLabel = 'Count' }) {
  if (!active || !payload?.length) return null;
  return (
    <Box sx={{ bgcolor: 'background.paper', border: '1px solid', borderColor: 'divider', borderRadius: 1, px: 1.5, py: 1, boxShadow: 2 }}>
      <Typography variant="subtitle2" fontWeight={700}>{fmt(payload[0].value)}</Typography>
      <Typography variant="caption" color="text.secondary">
        {payload[0].payload?.label || label || payload[0].name} · {payload[0].name === 'count' ? valueLabel : payload[0].name}
      </Typography>
    </Box>
  );
}

function KpiTile({ label, value, hint, tone = 'text.primary', progress }) {
  return (
    <Card variant="outlined" sx={{ p: 2, height: '100%', borderRadius: 2 }}>
      <Typography variant="caption" color="text.secondary" fontWeight={600} sx={{ textTransform: 'uppercase', letterSpacing: '0.04em' }}>
        {label}
      </Typography>
      <Typography variant="h5" fontWeight={700} sx={{ color: tone, mt: 0.5, lineHeight: 1.2 }}>{value}</Typography>
      {progress !== undefined && progress !== null && (
        <LinearProgress
          variant="determinate"
          value={Math.min(progress, 100)}
          sx={{
            mt: 1, height: 6, borderRadius: 3, bgcolor: 'grey.100',
            '& .MuiLinearProgress-bar': { borderRadius: 3, bgcolor: progress > 90 ? 'error.main' : progress > 70 ? 'warning.main' : 'primary.main' },
          }}
        />
      )}
      {hint && <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mt: 0.75 }}>{hint}</Typography>}
    </Card>
  );
}

function ChartBox({ title, subtitle, children, height = 260 }) {
  return (
    <Card variant="outlined" sx={{ p: 2, height: '100%', borderRadius: 2 }}>
      <Typography variant="subtitle2" fontWeight={700}>{title}</Typography>
      {subtitle && <Typography variant="caption" color="text.secondary">{subtitle}</Typography>}
      <Box sx={{ height, mt: 1.5 }}>{children}</Box>
    </Card>
  );
}

function EmptyChart({ text = 'No data yet.' }) {
  return (
    <Stack sx={{ alignItems: 'center', justifyContent: 'center', height: '100%' }}>
      <Typography variant="body2" color="text.secondary">{text}</Typography>
    </Stack>
  );
}

// Vertical bars over ordered categories (time, recency buckets).
function ColumnChart({ data, valueLabel, tickFormatter, color = SEQUENTIAL_HUE, labels = true }) {
  if (!data?.length || !total(data)) return <EmptyChart />;
  return (
    <ResponsiveContainer width="100%" height="100%">
      <BarChart data={data} margin={{ top: 18, right: 8, left: -12, bottom: 0 }} barCategoryGap="20%">
        <CartesianGrid strokeDasharray="3 3" stroke={GRID} vertical={false} />
        <XAxis dataKey="name" tick={AXIS_TICK} tickFormatter={tickFormatter} axisLine={false} tickLine={false} interval="preserveStartEnd" />
        <YAxis allowDecimals={false} tick={AXIS_TICK} axisLine={false} tickLine={false} />
        <Tooltip content={<ChartTooltip valueLabel={valueLabel} />} cursor={{ fill: 'rgba(79,70,229,0.05)' }} />
        <Bar dataKey="count" fill={color} radius={[4, 4, 0, 0]}>
          {labels && <LabelList dataKey="count" position="top" style={{ fontSize: 11, fill: '#475569', fontWeight: 600 }} formatter={(v) => (v ? v : '')} />}
        </Bar>
      </BarChart>
    </ResponsiveContainer>
  );
}

// Horizontal bars for ranked, named categories (models, devices, versions).
function RankChart({ data, valueLabel }) {
  if (!data?.length || !total(data)) return <EmptyChart />;
  return (
    <ResponsiveContainer width="100%" height="100%">
      <BarChart data={data} layout="vertical" margin={{ top: 0, right: 36, left: 8, bottom: 0 }} barSize={16}>
        <CartesianGrid strokeDasharray="3 3" stroke={GRID} horizontal={false} />
        <XAxis type="number" allowDecimals={false} tick={AXIS_TICK} axisLine={false} tickLine={false} />
        <YAxis type="category" dataKey="name" width={130} tick={{ ...AXIS_TICK, fill: '#334155' }} tickFormatter={(v) => truncate(v, 20)} axisLine={false} tickLine={false} />
        <Tooltip content={<ChartTooltip valueLabel={valueLabel} />} cursor={{ fill: 'rgba(79,70,229,0.05)' }} />
        <Bar dataKey="count" fill={SEQUENTIAL_HUE} radius={[0, 4, 4, 0]}>
          <LabelList dataKey="count" position="right" style={{ fontSize: 11, fill: '#475569', fontWeight: 600 }} />
        </Bar>
      </BarChart>
    </ResponsiveContainer>
  );
}

// Share of a whole across a few named categories; legend carries name and count.
function ShareChart({ data, colorFor }) {
  if (!data?.length || !total(data)) return <EmptyChart />;
  const sum = total(data);
  const colors = data.map((item, index) => (
    colorFor?.(item.name) || (item.name === 'Other' || item.name === 'Unknown' ? OTHER_COLOR : CATEGORICAL_COLORS[index % CATEGORICAL_COLORS.length])
  ));
  return (
    <ResponsiveContainer width="100%" height="100%">
      <PieChart>
        <Pie data={data} dataKey="count" nameKey="name" innerRadius="55%" outerRadius="80%" paddingAngle={data.length > 1 ? 2 : 0} stroke="#fff" strokeWidth={2}>
          {data.map((item, index) => <Cell key={item.name} fill={colors[index]} />)}
        </Pie>
        <Tooltip formatter={(value, name) => [`${fmt(value)} (${Math.round((value / sum) * 100)}%)`, name]} />
        <Legend
          layout="vertical"
          align="right"
          verticalAlign="middle"
          iconType="circle"
          iconSize={8}
          formatter={(value, entry) => (
            <Typography component="span" variant="caption" sx={{ color: 'text.primary' }}>
              {truncate(value, 24)} <b>{fmt(entry.payload.count)}</b>
            </Typography>
          )}
        />
      </PieChart>
    </ResponsiveContainer>
  );
}

// One stacked bar: where every licence seat goes.
function SeatBreakdown({ licence, source }) {
  if (!licence) {
    return <Alert severity="info">No {source} licence is recorded. Add one under IT Assets → Software Licenses.</Alert>;
  }
  const usage = licence.device_usage;
  const cap = licence.total_seats || 0;
  const segments = usage
    ? SEAT_SEGMENTS.map((segment) => ({ ...segment, value: usage[segment.key] || 0 })).filter((segment) => segment.value)
    : [{ key: 'used', label: 'Used', color: '#4F46E5', value: licence.used_seats }];
  if (cap > licence.used_seats) {
    segments.push({ key: 'available', label: 'Available', color: '#E2E8F0', value: cap - licence.used_seats, hint: 'Seats not in use' });
  }
  const width = Math.max(cap, licence.used_seats, 1);
  return (
    <Box>
      <Stack direction="row" sx={{ alignItems: 'baseline', justifyContent: 'space-between', mb: 1 }}>
        <Typography variant="subtitle2" fontWeight={700}>
          {fmt(licence.used_seats)} of {cap ? fmt(cap) : 'an unknown number of'} seats in use
        </Typography>
        <Typography variant="caption" color="text.secondary">
          {licence.expiry_date ? `Licence expires ${fmtDate(licence.expiry_date)}` : 'No expiry recorded'}
        </Typography>
      </Stack>
      <Box sx={{ display: 'flex', gap: '2px', height: 14, borderRadius: 1, overflow: 'hidden' }}>
        {segments.map((segment) => (
          <MuiTooltip key={segment.key} title={`${segment.label}: ${fmt(segment.value)}${segment.hint ? ` · ${segment.hint}` : ''}`}>
            <Box sx={{ width: `${(segment.value / width) * 100}%`, bgcolor: segment.color, minWidth: 3 }} />
          </MuiTooltip>
        ))}
      </Box>
      <Stack direction="row" spacing={2} useFlexGap sx={{ flexWrap: 'wrap', mt: 1 }}>
        {segments.map((segment) => (
          <Stack sx={{ alignItems: 'center' }} key={segment.key} direction="row" spacing={0.75}>
            <Box sx={{ width: 10, height: 10, borderRadius: '2px', bgcolor: segment.color }} />
            <Typography variant="caption" color="text.secondary">
              {segment.label} <Box component="span" sx={{ fontWeight: 700, color: 'text.primary' }}>{fmt(segment.value)}</Box>
            </Typography>
          </Stack>
        ))}
        {usage?.no_agent > 0 && (
          <Typography variant="caption" color="text.secondary">· {usage.no_agent} listed without an agent (no seat)</Typography>
        )}
      </Stack>
    </Box>
  );
}

function StatusChip({ app }) {
  if (app.connected) return <Chip icon={<CheckCircleIcon />} label="Connected" size="small" color="success" variant="outlined" />;
  if (app.status === 'Error') return <Chip icon={<ErrorIcon />} label="Error" size="small" color="error" variant="outlined" />;
  return <Chip icon={<RemoveCircleOutlineIcon />} label={app.status || 'Not set up'} size="small" variant="outlined" />;
}

function AppSection({ app, children }) {
  const navigate = useNavigate();
  return (
    <Card id={`app-${app.key}`} sx={{ p: { xs: 2, sm: 2.5 }, mb: 3, borderRadius: 2, scrollMarginTop: 80 }}>
      <Stack direction={{ xs: 'column', sm: 'row' }} spacing={1} sx={{ alignItems: { xs: 'flex-start', sm: 'center' }, justifyContent: 'space-between', mb: 2 }}>
        <Box>
          <Stack sx={{ alignItems: 'center' }} direction="row" spacing={1}>
            <Typography variant="h6" fontWeight={700}>{app.label}</Typography>
            <StatusChip app={app} />
          </Stack>
          <Typography variant="body2" color="text.secondary">
            {app.description}
            {app.fetched_at && ` · data from ${new Date(app.fetched_at).toLocaleString()}`}
          </Typography>
        </Box>
        <Button size="small" startIcon={<SettingsIcon />} onClick={() => navigate(MANAGE_PATH[app.key])}>
          Manage
        </Button>
      </Stack>
      {app.status === 'Error' && <Alert severity="error" sx={{ mb: 2 }}>Could not read {app.label}: {app.error}</Alert>}
      {app.warning && <Alert severity="warning" sx={{ mb: 2 }}>{app.warning}</Alert>}
      {!app.connected && app.status !== 'Error'
        ? <Alert severity="info">{app.label} is not set up. Connect it from the Integrations page to see its usage here.</Alert>
        : children}
    </Card>
  );
}

const pct = (part, whole) => (whole ? Math.round((part / whole) * 100) : null);

function SureMDMSection({ app }) {
  const { metrics = {}, charts = {}, licence } = app;
  const fresh = charts.last_seen?.[0]?.count || 0;
  return (
    <>
      <Grid container spacing={2} sx={{ mb: 2 }}>
        <Grid size={{ xs: 6, md: 3 }}><KpiTile label="Enrolled devices" value={fmt(metrics.devices)} /></Grid>
        <Grid size={{ xs: 6, md: 3 }}>
          <KpiTile label="Seats used" value={licence ? `${fmt(licence.used_seats)} / ${fmt(licence.total_seats)}` : '--'} progress={licence && pct(licence.used_seats, licence.total_seats)} />
        </Grid>
        <Grid size={{ xs: 6, md: 3 }}><KpiTile label="Issued to employees" value={fmt(licence?.device_usage?.issued)} hint="Matched to an assigned asset" /></Grid>
        <Grid size={{ xs: 6, md: 3 }}><KpiTile label="Checked in today" value={fmt(fresh)} hint={`${pct(fresh, metrics.devices) ?? 0}% of devices in the last 24 hours`} /></Grid>
      </Grid>
      <Box sx={{ mb: 2 }}><SeatBreakdown licence={licence} source="SureMDM" /></Box>
      <Grid container spacing={2}>
        <Grid size={{ xs: 12, md: 6 }}>
          <ChartBox title="Last check-in" subtitle="How recently each device contacted SureMDM">
            <ColumnChart data={charts.last_seen} valueLabel="Devices" />
          </ChartBox>
        </Grid>
        <Grid size={{ xs: 12, md: 6 }}>
          <ChartBox title="Device groups" subtitle="SureMDM group each device belongs to">
            <ShareChart data={charts.categories} />
          </ChartBox>
        </Grid>
        <Grid size={{ xs: 12, md: 6 }}>
          <ChartBox title="Manufacturers" subtitle="Enrolled devices by maker">
            <RankChart data={charts.manufacturers} valueLabel="Devices" />
          </ChartBox>
        </Grid>
        <Grid size={{ xs: 12, md: 6 }}>
          <ChartBox title="Top models" subtitle="Most common device models">
            <RankChart data={charts.models} valueLabel="Devices" />
          </ChartBox>
        </Grid>
      </Grid>
    </>
  );
}

function TrellixSection({ app }) {
  const { metrics = {}, charts = {}, licence } = app;
  const events = `${fmt(metrics.events_30d)}${metrics.events_capped ? '+' : ''}`;
  return (
    <>
      <Grid container spacing={2} sx={{ mb: 2 }}>
        <Grid size={{ xs: 6, md: 3 }}>
          <KpiTile label="Devices with agent" value={fmt(metrics.with_agent)} hint={`${fmt(metrics.without_agent)} more listed without an agent`} />
        </Grid>
        <Grid size={{ xs: 6, md: 3 }}>
          <KpiTile label="Seats used" value={licence ? `${fmt(licence.used_seats)} / ${licence.total_seats ? fmt(licence.total_seats) : '?'}` : '--'} progress={licence && pct(licence.used_seats, licence.total_seats)} />
        </Grid>
        <Grid size={{ xs: 6, md: 3 }}>
          <KpiTile
            label="Events, last 30 days"
            value={events}
            hint={metrics.events_capped ? 'Only the latest 500 events are read' : undefined}
          />
        </Grid>
        <Grid size={{ xs: 6, md: 3 }}><KpiTile label="Devices with events" value={fmt(metrics.threat_devices_30d)} hint="In the last 30 days" /></Grid>
      </Grid>
      <Box sx={{ mb: 2 }}><SeatBreakdown licence={licence} source="Trellix" /></Box>
      <Grid container spacing={2}>
        <Grid size={{ xs: 12 }}>
          <ChartBox title="Events per day" subtitle="Threat and operational events reported in the last 30 days" height={220}>
            <ColumnChart data={charts.events_per_day} valueLabel="Events" tickFormatter={shortDay} labels={false} />
          </ChartBox>
        </Grid>
        <Grid size={{ xs: 12, md: 6 }}>
          <ChartBox title="Devices with the most events" subtitle="Last 30 days: a spike on one device is worth a look">
            <RankChart data={charts.top_event_devices} valueLabel="Events" />
          </ChartBox>
        </Grid>
        <Grid size={{ xs: 12, md: 6 }}>
          <ChartBox title="Event types" subtitle="Last 30 days">
            <RankChart data={charts.event_types} valueLabel="Events" />
          </ChartBox>
        </Grid>
        <Grid size={{ xs: 12, md: 6 }}>
          <ChartBox title="Severity" subtitle="Trellix rating of the detection type, most severe first in the scale">
            <RankChart data={charts.event_severity} valueLabel="Events" />
          </ChartBox>
        </Grid>
        <Grid size={{ xs: 12, md: 6 }}>
          <ChartBox title="Action taken" subtitle="What the agent did about each event">
            <RankChart data={charts.event_actions} valueLabel="Events" />
          </ChartBox>
        </Grid>
        <Grid size={{ xs: 12, md: 6 }}>
          <ChartBox title="Last communication" subtitle="Agents that stop reporting are no longer protected">
            <ColumnChart data={charts.last_communication} valueLabel="Devices" />
          </ChartBox>
        </Grid>
        <Grid size={{ xs: 12, md: 6 }}>
          <ChartBox title="Agent versions" subtitle="Older versions are candidates for an update">
            <RankChart data={charts.agent_versions} valueLabel="Devices" />
          </ChartBox>
        </Grid>
        <Grid size={{ xs: 12, md: 6 }}>
          <ChartBox title="Operating systems" subtitle="All devices listed in Trellix">
            <ShareChart data={charts.os} />
          </ChartBox>
        </Grid>
      </Grid>
    </>
  );
}

function TeamViewerSection({ app }) {
  const { metrics = {}, charts = {} } = app;
  return (
    <>
      <Grid container spacing={2} sx={{ mb: 2 }}>
        <Grid size={{ xs: 6, md: 3 }}><KpiTile label="Devices" value={fmt(metrics.devices)} /></Grid>
        <Grid size={{ xs: 6, md: 3 }}><KpiTile label="Online now" value={fmt(metrics.online)} tone="success.main" /></Grid>
        <Grid size={{ xs: 6, md: 3 }}><KpiTile label="Offline" value={fmt(metrics.offline)} /></Grid>
        <Grid size={{ xs: 6, md: 3 }}><KpiTile label="Assigned to a user" value={fmt(metrics.assigned)} /></Grid>
      </Grid>
      <Grid container spacing={2}>
        <Grid size={{ xs: 12, md: 4 }}>
          <ChartBox title="Online status" subtitle="Right now">
            <ShareChart data={charts.online_states} colorFor={(name) => STATUS_COLORS[name]} />
          </ChartBox>
        </Grid>
        <Grid size={{ xs: 12, md: 4 }}>
          <ChartBox title="Last seen (offline devices)" subtitle="How long since each offline device connected">
            <ColumnChart data={charts.last_seen} valueLabel="Devices" />
          </ChartBox>
        </Grid>
        <Grid size={{ xs: 12, md: 4 }}>
          <ChartBox title="Device list" subtitle="Where each device is managed in TeamViewer">
            <ShareChart data={charts.sources} />
          </ChartBox>
        </Grid>
      </Grid>
    </>
  );
}

function SynthesiaSection({ app }) {
  const { metrics = {}, charts = {} } = app;
  const credits = (charts.per_month || []).map((row) => ({ name: row.name, count: row.credits }));
  const videos = (charts.per_month || []).map((row) => ({ name: row.name, count: row.videos }));
  return (
    <>
      <Grid container spacing={2} sx={{ mb: 2 }}>
        <Grid size={{ xs: 6, md: 3 }}>
          <KpiTile
            label="Credits used this cycle"
            value={metrics.credit_allowance ? `${fmt(metrics.credits_used_cycle)} / ${fmt(metrics.credit_allowance)}` : fmt(metrics.credits_used_cycle)}
            progress={pct(metrics.credits_used_cycle, metrics.credit_allowance)}
            hint={metrics.credits_used_is_estimate ? 'Estimated from video lengths' : 'Entered from the Synthesia dashboard'}
          />
        </Grid>
        <Grid size={{ xs: 6, md: 3 }}>
          <KpiTile label="Plan" value={metrics.plan_name || '--'} hint={metrics.renews_on ? `Renews ${fmtDate(metrics.renews_on)}` : undefined} />
        </Grid>
        <Grid size={{ xs: 6, md: 3 }}><KpiTile label="Videos" value={fmt(metrics.videos)} hint={`${fmt(metrics.published)} published`} /></Grid>
        <Grid size={{ xs: 6, md: 3 }}><KpiTile label="Video minutes" value={fmt(metrics.total_minutes)} hint="All videos in the workspace" /></Grid>
      </Grid>
      <Grid container spacing={2}>
        <Grid size={{ xs: 12, md: 6 }}>
          <ChartBox title="Credits by month" subtitle="Estimated from the length of videos created each month">
            <ColumnChart data={credits} valueLabel="Credits" tickFormatter={shortMonth} labels={false} />
          </ChartBox>
        </Grid>
        <Grid size={{ xs: 12, md: 6 }}>
          <ChartBox title="Videos created by month" subtitle="Last 12 months">
            <ColumnChart data={videos} valueLabel="Videos" tickFormatter={shortMonth} />
          </ChartBox>
        </Grid>
      </Grid>
    </>
  );
}

function WarrantySection({ app }) {
  const navigate = useNavigate();
  const { metrics = {}, charts = {}, expiring = [] } = app;
  return (
    <>
      <Grid container spacing={2} sx={{ mb: 2 }}>
        <Grid size={{ xs: 12 }}>
          <Stack direction="row" spacing={1} sx={{ alignItems: 'center' }}>
            <Typography variant="body2" sx={{ color: 'text.secondary', flex: 1 }}>
              {fmt(metrics.with_warranty)} of {fmt(metrics.assets_checked)} devices have a known warranty.
            </Typography>
            <Button size="small" variant="outlined" onClick={() => navigate('/inventory/warranty')}>
              Open Warranty Look-up
            </Button>
          </Stack>
        </Grid>
        <Grid size={{ xs: 6, md: 3 }}><KpiTile label="Devices" value={fmt(metrics.assets_checked)} /></Grid>
        <Grid size={{ xs: 6, md: 3 }}><KpiTile label="Under warranty" value={fmt(metrics.active)} tone="success.main" /></Grid>
        <Grid size={{ xs: 6, md: 3 }}><KpiTile label="Expiring in 90 days" value={fmt(metrics.expiring_90d)} tone={metrics.expiring_90d ? 'warning.main' : undefined} /></Grid>
        <Grid size={{ xs: 6, md: 3 }}><KpiTile label="Out of warranty" value={fmt(metrics.expired)} tone={metrics.expired ? 'error.main' : undefined} /></Grid>
      </Grid>
      <Grid container spacing={2}>
        <Grid size={{ xs: 12, md: 4 }}>
          <ChartBox title="Warranty status" subtitle="All laptops, screens and phones">
            <ShareChart data={charts.status} colorFor={(name) => STATUS_COLORS[name] || OTHER_COLOR} />
          </ChartBox>
        </Grid>
        <Grid size={{ xs: 12, md: 4 }}>
          <ChartBox title="Warranties ending" subtitle="Active warranties by the quarter they end">
            <ColumnChart data={charts.ending_by_quarter} valueLabel="Assets" />
          </ChartBox>
        </Grid>
        <Grid size={{ xs: 12, md: 4 }}>
          <ChartBox title="Manufacturers" subtitle="All laptops, screens and phones">
            <ShareChart data={charts.manufacturers} />
          </ChartBox>
        </Grid>
        {expiring.length > 0 && (
          <Grid size={{ xs: 12 }}>
            <Card variant="outlined" sx={{ borderRadius: 2 }}>
              <Typography variant="subtitle2" sx={{ fontWeight: 700, px: 2, pt: 2 }}>Ending in the next 90 days</Typography>
              <Table size="small">
                <TableHead>
                  <TableRow><TableCell>Asset</TableCell><TableCell>Product</TableCell><TableCell>Ends</TableCell><TableCell align="right">Days left</TableCell></TableRow>
                </TableHead>
                <TableBody>
                  {expiring.map((row) => (
                    <TableRow key={row.asset_pk} hover sx={{ cursor: 'pointer' }} onClick={() => navigate(`/inventory/assets/${row.asset_pk}`)}>
                      <TableCell>{row.asset_id}</TableCell>
                      <TableCell>{row.product || '--'}</TableCell>
                      <TableCell>{fmtDate(row.end_date)}</TableCell>
                      <TableCell align="right">{row.days_left}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </Card>
          </Grid>
        )}
      </Grid>
    </>
  );
}

function GoogleWorkspaceSection({ app }) {
  const navigate = useNavigate();
  const { metrics = {}, charts = {}, sharing } = app;
  return (
    <>
      <Grid container spacing={2} sx={{ mb: 2 }}>
        <Grid size={{ xs: 6, md: 3 }}>
          <KpiTile
            label="Active users"
            value={fmt(metrics.active_users)}
            hint={`${fmt(metrics.suspended)} suspended · ${fmt(metrics.archived)} archived · ${fmt(metrics.domains)} domains`}
          />
        </Grid>
        <Grid size={{ xs: 6, md: 3 }}>
          <KpiTile
            label="2-step verification"
            value={`${pct(metrics.two_sv_enrolled, metrics.active_users) ?? 0}%`}
            progress={pct(metrics.two_sv_enrolled, metrics.active_users)}
            hint={`${fmt(metrics.active_users - metrics.two_sv_enrolled)} active users not enrolled`}
          />
        </Grid>
        <Grid size={{ xs: 6, md: 3 }}>
          <KpiTile label="Admins" value={fmt(metrics.admins)} hint="Super and delegated admins" />
        </Grid>
        <Grid size={{ xs: 6, md: 3 }}>
          <KpiTile label="Registered devices" value={fmt(metrics.devices)} hint="Phones and computers signed in to Google" />
        </Grid>
      </Grid>
      <Grid container spacing={2}>
        <Grid size={{ xs: 12, md: 6 }}>
          <ChartBox title="Last sign-in" subtitle="Active users by when they last signed in to Google">
            <ColumnChart data={charts.last_sign_in} valueLabel="Users" />
          </ChartBox>
        </Grid>
        <Grid size={{ xs: 12, md: 6 }}>
          <ChartBox title="2-step verification" subtitle="Active users enrolled in 2SV">
            <ShareChart
              data={charts.two_sv}
              colorFor={(name) => (name === 'Not enrolled' ? '#EF4444' : '#10B981')}
            />
          </ChartBox>
        </Grid>
        <Grid size={{ xs: 12, md: 6 }}>
          <ChartBox title="Users by domain" subtitle="All accounts, including suspended">
            <RankChart data={charts.domains} valueLabel="Users" />
          </ChartBox>
        </Grid>
        <Grid size={{ xs: 12, md: 6 }}>
          <ChartBox title="New accounts by month" subtitle="Accounts created in the last 12 months">
            <ColumnChart data={charts.new_accounts} valueLabel="Accounts" tickFormatter={shortMonth} />
          </ChartBox>
        </Grid>
        <Grid size={{ xs: 12, md: 4 }}>
          <ChartBox title="Device types" subtitle="Registered devices">
            <ShareChart data={charts.device_types} />
          </ChartBox>
        </Grid>
        <Grid size={{ xs: 12, md: 4 }}>
          <ChartBox title="Device platforms" subtitle="Operating system family">
            <RankChart data={charts.device_platforms} valueLabel="Devices" />
          </ChartBox>
        </Grid>
        <Grid size={{ xs: 12, md: 4 }}>
          <ChartBox title="Device last sync" subtitle="When each device last synced with Google">
            <ColumnChart data={charts.device_last_sync} valueLabel="Devices" />
          </ChartBox>
        </Grid>
        <Grid size={{ xs: 12 }}>
          {sharing ? (
            <Grid container spacing={2}>
              <Grid size={{ xs: 12, md: 4 }}>
                <KpiTile
                  label="Shared outside the company"
                  value={fmt(sharing.outside_files)}
                  tone={sharing.outside_files ? 'warning.main' : undefined}
                  hint={`Files shared externally or with anyone with the link · scan of ${new Date(sharing.scanned_at).toLocaleDateString()}`}
                />
              </Grid>
              <Grid size={{ xs: 12, md: 4 }}>
                <ChartBox title="Who files are shared with" subtitle="All sharing entries from the last Drive scan" height={220}>
                  <ShareChart data={sharing.audience} />
                </ChartBox>
              </Grid>
              <Grid size={{ xs: 12, md: 4 }}>
                <ChartBox title="Most outside sharing" subtitle="Owners with the most external or public shares" height={220}>
                  <RankChart data={sharing.top_outside_owners} valueLabel="Shares" />
                </ChartBox>
              </Grid>
            </Grid>
          ) : (
            <Alert
              severity="info"
              action={<Button size="small" onClick={() => navigate('/google-workspace/drive-sharing')}>Open Drive sharing</Button>}
            >
              No Drive sharing scan has finished yet. Run one to see what is shared outside the company here.
            </Alert>
          )}
        </Grid>
      </Grid>
    </>
  );
}

const SECTIONS = {
  suremdm: SureMDMSection,
  trellix: TrellixSection,
  teamviewer: TeamViewerSection,
  synthesia: SynthesiaSection,
  google_workspace: GoogleWorkspaceSection,
  warranty: WarrantySection,
};

// The headline number on each app's overview card.
const HEADLINE = {
  suremdm: (app) => [`${fmt(app.metrics?.devices)}`, 'devices enrolled'],
  trellix: (app) => [`${fmt(app.metrics?.with_agent)}`, 'devices protected'],
  teamviewer: (app) => [`${fmt(app.metrics?.online)} / ${fmt(app.metrics?.devices)}`, 'devices online'],
  synthesia: (app) => [
    app.metrics?.credit_allowance ? `${pct(app.metrics.credits_used_cycle, app.metrics.credit_allowance)}%` : fmt(app.metrics?.videos),
    app.metrics?.credit_allowance ? 'of credits used this cycle' : 'videos',
  ],
  google_workspace: (app) => [`${fmt(app.metrics?.active_users)}`, 'active users'],
  warranty: (app) => [`${fmt(app.metrics?.active)}`, 'assets under warranty'],
};

function IntegrationsDashboard() {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState('');

  const load = useCallback(async (refresh = false) => {
    if (refresh) setRefreshing(true);
    setError('');
    try {
      const res = await api.get(`/integrations/overview/${refresh ? '?refresh=1' : ''}`);
      setData(res.data);
    } catch (err) {
      setError(err.response?.data?.detail || 'Could not load the integrations dashboard.');
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  useEffect(() => { load(); }, [load]);

  const apps = data?.apps || [];

  return (
    <Box>
      <Stack direction={{ xs: 'column', sm: 'row' }} spacing={1} sx={{ alignItems: { xs: 'flex-start', sm: 'center' }, justifyContent: 'space-between', mb: 2.5 }}>
        <Box>
          <Typography variant="h6" fontWeight={700}>Integrations Dashboard</Typography>
          <Typography variant="body2" color="text.secondary">
            Usage and licence information from every connected app
            {data ? ` · figures are kept for up to ${data.cache_minutes} minutes` : ''}
          </Typography>
        </Box>
        <Button variant="outlined" startIcon={<RefreshIcon />} onClick={() => load(true)} disabled={refreshing || loading}>
          {refreshing ? 'Refreshing...' : 'Refresh now'}
        </Button>
      </Stack>
      {refreshing && <LinearProgress sx={{ mb: 2 }} />}
      {error && <Alert severity="error" sx={{ mb: 2 }}>{error}</Alert>}

      {loading ? (
        <Grid container spacing={2}>
          {[0, 1, 2, 3, 4, 5].map((key) => (
            <Grid key={key} size={{ xs: 12, sm: 6, md: 4, lg: 2 }}><Skeleton variant="rounded" height={120} /></Grid>
          ))}
          <Grid size={{ xs: 12 }}><Skeleton variant="rounded" height={420} /></Grid>
        </Grid>
      ) : (
        <>
          <Grid container spacing={2} sx={{ mb: 3 }}>
            {apps.map((app) => {
              const [value, caption] = app.connected ? HEADLINE[app.key](app) : ['--', app.status || 'Not set up'];
              return (
                <Grid key={app.key} size={{ xs: 12, sm: 6, md: 4, lg: 2 }}>
                  <Card sx={{ height: '100%', borderRadius: 2 }}>
                    <CardActionArea
                      sx={{ p: 2, height: '100%' }}
                      onClick={() => document.getElementById(`app-${app.key}`)?.scrollIntoView({ behavior: 'smooth' })}
                    >
                      <Stack sx={{ alignItems: 'center', justifyContent: 'space-between' }} direction="row" spacing={1}>
                        <Typography variant="subtitle2" fontWeight={700} noWrap>{app.label}</Typography>
                        <StatusChip app={app} />
                      </Stack>
                      <Typography variant="caption" color="text.secondary">{app.description}</Typography>
                      <Typography variant="h5" fontWeight={700} sx={{ mt: 1.5 }}>{value}</Typography>
                      <Typography variant="caption" color="text.secondary">{caption}</Typography>
                    </CardActionArea>
                  </Card>
                </Grid>
              );
            })}
          </Grid>

          {apps.map((app) => {
            const Section = SECTIONS[app.key];
            return (
              <AppSection key={app.key} app={app}>
                {Section ? <Section app={app} /> : null}
              </AppSection>
            );
          })}
        </>
      )}
    </Box>
  );
}

export default IntegrationsDashboard;
