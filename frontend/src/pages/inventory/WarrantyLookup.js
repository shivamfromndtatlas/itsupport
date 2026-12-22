import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Alert,
  Box,
  Button,
  Card,
  Chip,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Grid,
  IconButton,
  LinearProgress,
  MenuItem,
  Snackbar,
  Stack,
  TextField,
  Tooltip,
  Typography,
} from '@mui/material';
import EditIcon from '@mui/icons-material/Edit';
import SyncIcon from '@mui/icons-material/Sync';
import OpenInNewIcon from '@mui/icons-material/OpenInNew';
import DataTable from '../../components/common/DataTable';
import api from '../../api/axios';

const STATE_META = {
  active: { label: 'Active', color: 'success' },
  expiring: { label: 'Expiring in 90 days', color: 'warning' },
  expired: { label: 'Expired', color: 'error' },
  unknown: { label: 'Unknown', color: 'default' },
};

const SOURCE_LABELS = {
  dell: 'Dell TechDirect',
  lenovo: 'Lenovo support site',
  vendor: 'Vendor lookup',
  manual: 'Entered by hand',
  asset_record: 'Asset record',
  '': '—',
};

const fmtDate = (value) => (value ? new Date(`${String(value).slice(0, 10)}T00:00:00`).toLocaleDateString() : '—');

function SummaryTile({ label, value, color, active, onClick }) {
  return (
    <Card
      variant="outlined"
      onClick={onClick}
      sx={{
        p: 1.5,
        borderRadius: 2,
        cursor: 'pointer',
        borderColor: active ? 'primary.main' : 'divider',
        bgcolor: active ? 'action.selected' : 'background.paper',
      }}
    >
      <Typography variant="caption" sx={{ color: 'text.secondary' }}>{label}</Typography>
      <Typography variant="h5" sx={{ fontWeight: 700, color }}>{value}</Typography>
    </Card>
  );
}

function WarrantyLookup() {
  const navigate = useNavigate();
  const [rows, setRows] = useState([]);
  const [loading, setLoading] = useState(false);
  const [sync, setSync] = useState({ state: 'idle' });
  const [stateFilter, setStateFilter] = useState('');
  const [typeFilter, setTypeFilter] = useState('');
  const [editRow, setEditRow] = useState(null);
  const [form, setForm] = useState({ manual_plan: '', manual_end_date: '' });
  const [saving, setSaving] = useState(false);
  const [snack, setSnack] = useState({ open: false, msg: '', severity: 'success' });
  const pollRef = useRef(null);

  const showSnack = (msg, severity = 'success') => setSnack({ open: true, msg, severity });

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const { data } = await api.get('/inventory/warranty/');
      setRows(data.rows || []);
      setSync(data.sync || { state: 'idle' });
    } catch {
      showSnack('Failed to load warranty data.', 'error');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  // While a sync runs, poll its progress and reload the table when it ends.
  useEffect(() => {
    if (sync.state !== 'running') return undefined;
    pollRef.current = setInterval(async () => {
      try {
        const { data } = await api.get('/inventory/warranty/sync/');
        setSync(data);
        if (data.state !== 'running') {
          clearInterval(pollRef.current);
          load();
          if (data.state === 'finished') {
            showSnack(`Warranty sync finished: ${data.succeeded} found, ${data.failed} not found.`,
              data.failed ? 'warning' : 'success');
          } else {
            showSnack(data.error || 'Warranty sync failed.', 'error');
          }
        }
      } catch {
        clearInterval(pollRef.current);
      }
    }, 2000);
    return () => clearInterval(pollRef.current);
  }, [sync.state, load]);

  const startSync = async (onlyMissing) => {
    try {
      const { data } = await api.post('/inventory/warranty/sync/', { only_missing: onlyMissing });
      setSync(data);
    } catch (err) {
      showSnack(err.response?.data?.detail || 'Could not start the warranty sync.', 'error');
    }
  };

  const openEdit = (row) => {
    setEditRow(row);
    setForm({ manual_plan: row.manual_plan || '', manual_end_date: row.manual_end_date || '' });
  };

  const saveManual = async (clear = false) => {
    setSaving(true);
    try {
      const payload = clear ? { manual_plan: '', manual_end_date: '' } : form;
      const { data } = await api.patch(`/inventory/warranty/${editRow.id}/manual/`, payload);
      setRows((current) => current.map((row) => (row.id === data.id ? data : row)));
      setEditRow(null);
      showSnack(clear ? 'Manual warranty cleared.' : 'Warranty saved.');
    } catch (err) {
      const detail = err.response?.data;
      showSnack(detail?.manual_end_date || detail?.detail || 'Save failed.', 'error');
    } finally {
      setSaving(false);
    }
  };

  const counts = useMemo(() => {
    const result = { all: rows.length, active: 0, expiring: 0, expired: 0, unknown: 0 };
    rows.forEach((row) => { result[row.warranty_state] += 1; });
    return result;
  }, [rows]);

  const types = useMemo(() => [...new Set(rows.map((row) => row.asset_type))].sort(), [rows]);

  const visibleRows = useMemo(
    () => rows.filter((row) => {
      if (typeFilter && row.asset_type !== typeFilter) return false;
      if (stateFilter === 'active') return row.warranty_state === 'active' || row.warranty_state === 'expiring';
      if (stateFilter) return row.warranty_state === stateFilter;
      return true;
    }),
    [rows, stateFilter, typeFilter]
  );

  const columns = [
    {
      field: 'asset_id',
      headerName: 'Asset ID',
      width: 140,
      renderCell: ({ row, value }) => (
        <Box
          component="span"
          sx={{ color: 'primary.main', cursor: 'pointer', fontWeight: 600 }}
          onClick={() => navigate(`/inventory/assets/${row.id}`)}
        >
          {value}
        </Box>
      ),
    },
    { field: 'asset_type', headerName: 'Type', width: 130 },
    { field: 'brand', headerName: 'Brand', width: 100 },
    { field: 'model', headerName: 'Model', flex: 1, minWidth: 160 },
    { field: 'serial_number', headerName: 'Service tag / Serial', width: 160 },
    { field: 'assigned_to', headerName: 'Assigned to', width: 170, valueGetter: (value) => value || '' },
    {
      field: 'warranty_plan',
      headerName: 'Warranty plan',
      flex: 1.2,
      minWidth: 200,
      renderCell: ({ value }) => value || '—',
    },
    {
      field: 'warranty_end_date',
      headerName: 'Renew by',
      width: 120,
      renderCell: ({ value }) => fmtDate(value),
    },
    {
      field: 'days_left',
      headerName: 'Days left',
      width: 95,
      type: 'number',
      renderCell: ({ value }) => (value === null || value === undefined ? '—' : value),
    },
    {
      field: 'warranty_state',
      headerName: 'Status',
      width: 165,
      renderCell: ({ row, value }) => {
        const meta = STATE_META[value] || STATE_META.unknown;
        const chip = <Chip size="small" label={meta.label} color={meta.color} variant={value === 'unknown' ? 'outlined' : 'filled'} />;
        return row.lookup_error ? <Tooltip title={row.lookup_error}>{chip}</Tooltip> : chip;
      },
    },
    {
      field: 'source',
      headerName: 'Source',
      width: 150,
      valueGetter: (value) => SOURCE_LABELS[value] ?? value,
    },
    {
      field: 'actions',
      headerName: '',
      width: 90,
      sortable: false,
      renderCell: ({ row }) => (
        <Box>
          <Tooltip title="Enter warranty by hand">
            <IconButton size="small" onClick={() => openEdit(row)}>
              <EditIcon fontSize="small" />
            </IconButton>
          </Tooltip>
          {row.source_url && (
            <Tooltip title="Open on the vendor's support site">
              <IconButton size="small" component="a" href={row.source_url} target="_blank" rel="noopener noreferrer">
                <OpenInNewIcon fontSize="small" />
              </IconButton>
            </Tooltip>
          )}
        </Box>
      ),
    },
  ];

  const running = sync.state === 'running';
  const progress = running && sync.total ? Math.round((100 * (sync.done || 0)) / sync.total) : null;

  return (
    <Box>
      <Stack direction={{ xs: 'column', sm: 'row' }} spacing={1} sx={{ alignItems: { sm: 'center' }, mb: 2 }}>
        <Typography variant="body2" sx={{ color: 'text.secondary', flex: 1 }}>
          Warranty plan and renewal date for every laptop, screen and phone. Dell devices are looked up through
          TechDirect; Lenovo's site often blocks lookups, so enter those by hand with the edit button.
        </Typography>
        <Button variant="outlined" size="small" disabled={running} onClick={() => startSync(true)}>
          Look up missing
        </Button>
        <Button variant="contained" size="small" startIcon={<SyncIcon />} disabled={running} onClick={() => startSync(false)}>
          Refresh all
        </Button>
      </Stack>

      {running && (
        <Box sx={{ mb: 2 }}>
          <Typography variant="caption" sx={{ color: 'text.secondary' }}>
            Looking up warranties{sync.total ? `: ${sync.done || 0} of ${sync.total}` : '…'}
          </Typography>
          <LinearProgress variant={progress === null ? 'indeterminate' : 'determinate'} value={progress || 0} />
        </Box>
      )}

      <Grid container spacing={1.5} sx={{ mb: 2 }}>
        {[
          ['', 'All devices', counts.all, undefined],
          ['active', 'Under warranty', counts.active + counts.expiring, 'success.main'],
          ['expiring', 'Expiring in 90 days', counts.expiring, 'warning.main'],
          ['expired', 'Expired', counts.expired, 'error.main'],
          ['unknown', 'Unknown', counts.unknown, 'text.secondary'],
        ].map(([value, label, count, color]) => (
          <Grid key={label} size={{ xs: 6, sm: 4, md: 'grow' }}>
            <SummaryTile
              label={label}
              value={count}
              color={color}
              active={stateFilter === value}
              onClick={() => setStateFilter(value)}
            />
          </Grid>
        ))}
      </Grid>

      <DataTable
        title="Warranty Look-up"
        rows={visibleRows}
        columns={columns}
        loading={loading}
        onRefresh={load}
        searchable
        toolbar={(
          <TextField
            select
            size="small"
            label="Type"
            value={typeFilter}
            onChange={(event) => setTypeFilter(event.target.value)}
            sx={{ minWidth: 170 }}
          >
            <MenuItem value="">All types</MenuItem>
            {types.map((type) => <MenuItem key={type} value={type}>{type}</MenuItem>)}
          </TextField>
        )}
        initialState={{ sorting: { sortModel: [{ field: 'days_left', sort: 'asc' }] } }}
      />

      <Dialog open={Boolean(editRow)} onClose={() => setEditRow(null)} maxWidth="xs" fullWidth>
        <DialogTitle>Warranty for {editRow?.asset_id}</DialogTitle>
        <DialogContent sx={{ pt: '12px !important' }}>
          {editRow?.lookup_error && <Alert severity="info" sx={{ mb: 2 }}>{editRow.lookup_error}</Alert>}
          <Stack spacing={2}>
            <TextField
              label="Warranty plan"
              value={form.manual_plan}
              onChange={(event) => setForm({ ...form, manual_plan: event.target.value })}
              placeholder="e.g. 3Y Premier Support"
              fullWidth
            />
            <TextField
              type="date"
              label="Warranty end / renew by"
              value={form.manual_end_date}
              onChange={(event) => setForm({ ...form, manual_end_date: event.target.value })}
              slotProps={{ inputLabel: { shrink: true } }}
              fullWidth
            />
            <Typography variant="caption" sx={{ color: 'text.secondary' }}>
              What you enter here is shown instead of the vendor lookup. Clear it to go back to the lookup.
            </Typography>
          </Stack>
        </DialogContent>
        <DialogActions>
          {(editRow?.manual_plan || editRow?.manual_end_date) && (
            <Button color="error" onClick={() => saveManual(true)} disabled={saving} sx={{ mr: 'auto' }}>
              Clear
            </Button>
          )}
          <Button onClick={() => setEditRow(null)} sx={{ color: 'text.secondary' }}>Cancel</Button>
          <Button variant="contained" onClick={() => saveManual(false)} disabled={saving}>Save</Button>
        </DialogActions>
      </Dialog>

      <Snackbar open={snack.open} autoHideDuration={5000} onClose={() => setSnack({ ...snack, open: false })}>
        <Alert severity={snack.severity} onClose={() => setSnack({ ...snack, open: false })}>{snack.msg}</Alert>
      </Snackbar>
    </Box>
  );
}

export default WarrantyLookup;
