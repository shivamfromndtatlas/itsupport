import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Alert,
  Box,
  Button,
  Card,
  CardContent,
  Checkbox,
  Chip,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControlLabel,
  LinearProgress,
  Link,
  MenuItem,
  Stack,
  Tab,
  Tabs,
  TextField,
  Tooltip,
  Typography,
} from '@mui/material';
import ArrowBackIcon from '@mui/icons-material/ArrowBack';
import ClearIcon from '@mui/icons-material/Clear';
import DownloadIcon from '@mui/icons-material/Download';
import FolderIcon from '@mui/icons-material/Folder';
import FolderSharedIcon from '@mui/icons-material/FolderShared';
import InsertDriveFileOutlinedIcon from '@mui/icons-material/InsertDriveFileOutlined';
import LinkIcon from '@mui/icons-material/Link';
import PersonRemoveIcon from '@mui/icons-material/PersonRemove';
import RadarIcon from '@mui/icons-material/Radar';
import { DataGrid } from '@mui/x-data-grid';
import api from '../../api/axios';
import { StatCard, formatDateTime, gridSx } from './shared';

const BASE = '/integrations/google-drive-sharing';
const EMPTY_SELECTION = { type: 'include', ids: new Set() };
const REVOKE_BATCH = 50;
const POLL_MS = 4000;

const ROLE_LABELS = {
  organizer: 'Manager',
  fileOrganizer: 'Content manager',
  writer: 'Editor',
  commenter: 'Commenter',
  reader: 'Viewer',
};

const AUDIENCE = {
  external: { label: 'External', color: 'warning' },
  anyone: { label: 'Anyone with link', color: 'error' },
  internal: { label: 'Internal', color: 'default' },
};

export const sharedWithLabel = (share) => {
  if (share.permission_type === 'anyone') return share.discoverable ? 'Public on the web' : 'Anyone with the link';
  if (share.permission_type === 'domain') return `Everyone at ${share.domain}`;
  return share.email || share.display_name || 'Deleted account';
};

const isFolder = (share) => share.mime_type === 'application/vnd.google-apps.folder';
const isSelectable = (share) => !share.inherited && !share.revoked_at;

function selectedIdsFrom(model, rows) {
  // DataGrid can report "everything except these" after a header select-all.
  if (model.type === 'exclude') {
    return rows.filter(isSelectable).map((row) => row.id).filter((id) => !model.ids.has(id));
  }
  return Array.from(model.ids);
}

const csvCell = (value) => {
  const text = String(value ?? '');
  return /[",\n\r]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
};

const exportCsv = (rows) => {
  const header = ['Item', 'Type', 'Owner', 'Shared drive', 'Shared with', 'Share type', 'Access', 'Audience', 'Inherited', 'Modified', 'Link'];
  const lines = rows.map((row) => [
    row.file_name, isFolder(row) ? 'Folder' : 'File', row.owner_email, row.shared_drive_name, sharedWithLabel(row),
    row.permission_type, ROLE_LABELS[row.role] || row.role, AUDIENCE[row.audience]?.label || row.audience,
    row.inherited ? 'Yes' : 'No', row.modified_at || '', row.web_view_link,
  ]);
  const csv = [header, ...lines].map((line) => line.map(csvCell).join(',')).join('\r\n');
  const url = URL.createObjectURL(new Blob([`﻿${csv}`], { type: 'text/csv;charset=utf-8' }));
  const link = document.createElement('a');
  link.href = url;
  link.download = 'google-drive-sharing.csv';
  link.click();
  URL.revokeObjectURL(url);
};

function SetupHelp({ status }) {
  return (
    <Box component="ol" sx={{ m: 0, pl: 2.5, '& li': { mb: 0.5 } }}>
      <li>
        In the Google Cloud project that owns the service account, enable the <b>Google Drive API</b>.
      </li>
      <li>
        In the Admin console, go to Security &gt; API controls &gt; Domain-wide delegation, edit the entry for client ID{' '}
        <b>{status?.client_ids?.join(', ') || 'of the portal service account'}</b> and add this scope to the existing list:{' '}
        <Box component="code" sx={{ bgcolor: 'action.hover', px: 0.5, borderRadius: 0.5 }}>{status?.required_scope}</Box>
      </li>
      <li>Wait a few minutes for Google to apply it, then run a scan.</li>
    </Box>
  );
}

function ScanErrors({ scan }) {
  const [open, setOpen] = useState(false);
  if (!scan?.errors?.length) return null;
  return (
    <Alert
      severity="warning"
      sx={{ mb: 2 }}
      action={<Button color="inherit" size="small" onClick={() => setOpen((v) => !v)}>{open ? 'Hide' : 'Show'}</Button>}
    >
      {scan.errors.length} {scan.errors.length === 1 ? 'account or drive' : 'accounts or drives'} could not be fully checked in the last scan, so
      their sharing may be missing from this list.
      {open && (
        <Box component="ul" sx={{ m: 0, mt: 1, pl: 2.5, maxHeight: 220, overflowY: 'auto' }}>
          {scan.errors.map((problem, index) => (
            <li key={index}>
              <b>{problem.target}</b>: {problem.error}
            </li>
          ))}
        </Box>
      )}
    </Alert>
  );
}

function RevocationHistory() {
  const [rows, setRows] = useState(null);
  const [error, setError] = useState('');

  useEffect(() => {
    api
      .get(`${BASE}/revocations/`)
      .then((res) => setRows(res.data.revocations))
      .catch((err) => setError(err.response?.data?.detail || 'Failed to load the removal history.'));
  }, []);

  const columns = [
    { field: 'revoked_at', headerName: 'When', width: 150, renderCell: ({ row }) => formatDateTime(row.revoked_at) },
    { field: 'revoked_by', headerName: 'Removed by', flex: 0.8, minWidth: 140 },
    { field: 'file_name', headerName: 'Item', flex: 1.3, minWidth: 180 },
    {
      field: 'owner_email',
      headerName: 'Owner / location',
      flex: 1,
      minWidth: 170,
      valueGetter: (value, row) => value || (row.shared_drive_name ? `Shared drive: ${row.shared_drive_name}` : '—'),
    },
    { field: 'shared_with', headerName: 'Access removed from', flex: 1.2, minWidth: 190 },
    { field: 'role', headerName: 'Access', width: 120, valueGetter: (value) => ROLE_LABELS[value] || value },
    {
      field: 'succeeded',
      headerName: 'Result',
      flex: 1,
      minWidth: 160,
      renderCell: ({ row }) => (
        <Tooltip title={row.message}>
          <Chip size="small" color={row.succeeded ? 'success' : 'error'} label={row.succeeded ? row.message : `Failed: ${row.message}`} />
        </Tooltip>
      ),
    },
  ];

  if (error) return <Alert severity="error">{error}</Alert>;
  if (!rows) return <CircularProgress size={22} />;
  return (
    <Box sx={{ overflowX: 'auto' }}>
      <DataGrid
        rows={rows}
        columns={columns}
        autoHeight
        disableRowSelectionOnClick
        pageSizeOptions={[25, 50, 100]}
        initialState={{ pagination: { paginationModel: { pageSize: 25 } } }}
        localeText={{ noRowsLabel: 'Nothing has been removed from the portal yet.' }}
        sx={{ ...gridSx, minWidth: 1000, '& .MuiDataGrid-row': { cursor: 'default' } }}
      />
    </Box>
  );
}

function GoogleWorkspaceDriveSharing() {
  const navigate = useNavigate();
  const [tab, setTab] = useState('shares');
  const [status, setStatus] = useState(null);
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState(null);

  const [search, setSearch] = useState('');
  const [debouncedSearch, setDebouncedSearch] = useState('');
  const [audience, setAudience] = useState('outside');
  const [location, setLocation] = useState('all');
  const [role, setRole] = useState('');
  const [includeInherited, setIncludeInherited] = useState(false);
  const [includeRevoked, setIncludeRevoked] = useState(false);

  const [selection, setSelection] = useState(EMPTY_SELECTION);
  const [confirmRows, setConfirmRows] = useState(null);
  const [revoking, setRevoking] = useState(null); // { done, total }

  const running = status?.running;
  const lastCompletedId = useRef(undefined); // undefined until the first status arrives

  useEffect(() => {
    const timer = setTimeout(() => setDebouncedSearch(search.trim()), 400);
    return () => clearTimeout(timer);
  }, [search]);

  const loadStatus = useCallback(async () => {
    try {
      const res = await api.get(`${BASE}/status/`);
      setStatus(res.data);
      return res.data;
    } catch (err) {
      setError(err.response?.data?.detail || 'Failed to load the scan status.');
      return null;
    }
  }, []);

  const loadShares = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const params = { audience: audience === 'all' ? '' : audience, location: location === 'all' ? '' : location, role, search: debouncedSearch };
      if (includeInherited) params.include_inherited = 1;
      if (includeRevoked) params.include_revoked = 1;
      const res = await api.get(`${BASE}/shares/`, { params });
      setData(res.data);
      setSelection(EMPTY_SELECTION);
    } catch (err) {
      setError(err.response?.data?.detail || 'Failed to load shared items.');
    } finally {
      setLoading(false);
    }
  }, [audience, location, role, debouncedSearch, includeInherited, includeRevoked]);

  useEffect(() => {
    loadStatus();
  }, [loadStatus]);

  useEffect(() => {
    loadShares();
  }, [loadShares]);

  // While a scan runs, poll its progress; when a newer scan completes, reload the list.
  useEffect(() => {
    if (!status) return undefined;
    const completedId = status.latest_completed?.id ?? null;
    if (lastCompletedId.current !== undefined && completedId !== lastCompletedId.current) loadShares();
    lastCompletedId.current = completedId;
    if (!running) return undefined;
    const timer = setTimeout(loadStatus, POLL_MS);
    return () => clearTimeout(timer);
  }, [status, running, loadStatus, loadShares]);

  const startScan = async () => {
    setNotice(null);
    try {
      await api.post(`${BASE}/scan/`);
    } catch (err) {
      if (err.response?.status !== 409) {
        setNotice({ severity: 'error', text: err.response?.data?.detail || 'Could not start a scan.' });
      }
    }
    loadStatus();
  };

  const rows = useMemo(() => data?.shares || [], [data]);
  const selectedIds = useMemo(() => selectedIdsFrom(selection, rows), [selection, rows]);
  const canRevoke = Boolean(status?.can_revoke);

  const revoke = async (targets) => {
    setConfirmRows(null);
    setNotice(null);
    const ids = targets.map((row) => row.id);
    const failures = [];
    let removed = 0;
    setRevoking({ done: 0, total: ids.length });
    for (let i = 0; i < ids.length; i += REVOKE_BATCH) {
      const batch = ids.slice(i, i + REVOKE_BATCH);
      try {
        const res = await api.post(`${BASE}/revoke/`, { share_ids: batch });
        removed += res.data.removed;
        res.data.results.filter((r) => !r.ok).forEach((r) => {
          const row = targets.find((t) => t.id === r.id);
          failures.push(`${row ? `${row.file_name} → ${sharedWithLabel(row)}` : r.id}: ${r.message}`);
        });
      } catch (err) {
        failures.push(err.response?.data?.detail || 'A request failed.');
        break;
      }
      setRevoking({ done: Math.min(i + REVOKE_BATCH, ids.length), total: ids.length });
    }
    setRevoking(null);
    setNotice({
      severity: failures.length ? (removed ? 'warning' : 'error') : 'success',
      text: `Removed ${removed} of ${ids.length} sharing ${ids.length === 1 ? 'entry' : 'entries'}.`,
      details: failures,
    });
    loadShares();
  };

  const hasFilters = search || audience !== 'outside' || location !== 'all' || role || includeInherited || includeRevoked;
  const reset = () => {
    setSearch('');
    setAudience('outside');
    setLocation('all');
    setRole('');
    setIncludeInherited(false);
    setIncludeRevoked(false);
  };

  const columns = [
    {
      field: 'file_name',
      headerName: 'Item',
      flex: 1.5,
      minWidth: 220,
      renderCell: ({ row }) => {
        const Icon = row.is_shared_drive_member ? FolderSharedIcon : isFolder(row) ? FolderIcon : InsertDriveFileOutlinedIcon;
        return (
          <Stack direction="row" spacing={1} alignItems="center" sx={{ minWidth: 0, height: '100%' }}>
            <Icon fontSize="small" sx={{ color: 'text.secondary', flexShrink: 0 }} />
            {row.web_view_link ? (
              <Link href={row.web_view_link} target="_blank" rel="noopener noreferrer" underline="hover" noWrap sx={{ fontWeight: 600, fontSize: 13.5 }}>
                {row.file_name || '(untitled)'}
              </Link>
            ) : (
              <Typography variant="body2" noWrap fontWeight={600}>{row.file_name || '(untitled)'}</Typography>
            )}
          </Stack>
        );
      },
    },
    {
      field: 'owner_email',
      headerName: 'Owner / location',
      flex: 1.1,
      minWidth: 190,
      valueGetter: (value, row) => value || `Shared drive: ${row.shared_drive_name}`,
      renderCell: ({ row }) =>
        row.owner_email ? (
          row.owner_email
        ) : (
          <Tooltip title={row.is_shared_drive_member ? 'Member of the shared drive itself: has access to everything in it.' : 'Item inside a shared drive.'}>
            <span>Shared drive: {row.shared_drive_name}{row.is_shared_drive_member ? ' (member)' : ''}</span>
          </Tooltip>
        ),
    },
    {
      field: 'shared_with',
      headerName: 'Shared with',
      flex: 1.3,
      minWidth: 210,
      valueGetter: (value, row) => sharedWithLabel(row),
      renderCell: ({ row }) => (
        <Stack direction="row" spacing={0.75} alignItems="center" sx={{ minWidth: 0, height: '100%' }}>
          {row.permission_type === 'anyone' && <LinkIcon fontSize="small" color="error" />}
          <Tooltip title={row.display_name && row.email ? row.display_name : ''}>
            <Typography variant="body2" noWrap>{sharedWithLabel(row)}</Typography>
          </Tooltip>
          {row.permission_type === 'group' && <Chip size="small" variant="outlined" label="Group" />}
        </Stack>
      ),
    },
    { field: 'role', headerName: 'Access', width: 125, valueGetter: (value) => ROLE_LABELS[value] || value },
    {
      field: 'audience',
      headerName: 'Audience',
      width: 150,
      valueGetter: (value) => AUDIENCE[value]?.label || value,
      renderCell: ({ row }) => (
        <Chip size="small" color={AUDIENCE[row.audience]?.color || 'default'} variant={row.audience === 'internal' ? 'outlined' : 'filled'} label={AUDIENCE[row.audience]?.label || row.audience} />
      ),
    },
    {
      field: 'modified_at',
      headerName: 'Modified',
      width: 140,
      valueGetter: (value) => (value ? new Date(value) : null),
      renderCell: ({ row }) => formatDateTime(row.modified_at),
    },
    {
      field: 'actions',
      headerName: '',
      width: 120,
      sortable: false,
      filterable: false,
      renderCell: ({ row }) => {
        if (row.revoked_at) return <Chip size="small" color="success" variant="outlined" label="Removed" />;
        if (row.inherited) {
          return (
            <Tooltip title="Access comes from a parent folder or the shared drive. Remove it there.">
              <Chip size="small" variant="outlined" label="Inherited" />
            </Tooltip>
          );
        }
        if (!canRevoke) return null;
        return (
          <Button size="small" color="error" onClick={() => setConfirmRows([row])} disabled={Boolean(revoking)}>
            Remove
          </Button>
        );
      },
    },
  ];

  const scan = data?.scan;
  const summary = data?.summary;
  const neverScanned = status && !status.latest_completed;
  const lastFailed = status?.latest?.status === 'failed' ? status.latest : null;

  return (
    <Box>
      <Stack direction={{ xs: 'column', sm: 'row' }} spacing={1.5} alignItems={{ sm: 'center' }} justifyContent="space-between" sx={{ mb: 2 }}>
        <Button startIcon={<ArrowBackIcon />} onClick={() => navigate('/google-workspace')} sx={{ alignSelf: 'flex-start' }}>
          All users
        </Button>
        <Stack direction="row" spacing={1}>
          <Button variant="outlined" size="small" startIcon={<DownloadIcon />} onClick={() => exportCsv(rows)} disabled={!rows.length}>
            Export CSV
          </Button>
          <Button
            variant="contained"
            size="small"
            startIcon={running ? <CircularProgress size={14} color="inherit" /> : <RadarIcon />}
            onClick={startScan}
            disabled={Boolean(running) || !status}
          >
            {running ? 'Scanning…' : 'Scan now'}
          </Button>
        </Stack>
      </Stack>

      {running && (
        <Alert severity="info" icon={<CircularProgress size={18} />} sx={{ mb: 2 }}>
          Scanning Drive sharing: {running.users_scanned} of {running.users_total || '…'} users checked, {running.shares_found} sharing entries found so
          far. Shared drives are checked after users. You can leave this page; the scan continues on the server.
          <LinearProgress
            variant={running.users_total ? 'determinate' : 'indeterminate'}
            value={running.users_total ? (100 * running.users_scanned) / running.users_total : 0}
            sx={{ mt: 1 }}
          />
        </Alert>
      )}
      {lastFailed && !running && (
        <Alert severity="error" sx={{ mb: 2 }}>
          The last scan ({formatDateTime(lastFailed.started_at)}) failed: {lastFailed.message}
          {/delegation|scope|Drive API/i.test(lastFailed.message) && (
            <Box sx={{ mt: 1 }}>
              <SetupHelp status={status} />
            </Box>
          )}
        </Alert>
      )}
      {neverScanned && !running && !lastFailed && (
        <Alert severity="info" sx={{ mb: 2 }}>
          <Typography variant="body2" fontWeight={700} sx={{ mb: 0.5 }}>
            No scan has been run yet. Before the first scan:
          </Typography>
          <SetupHelp status={status} />
          <Typography variant="body2" sx={{ mt: 1 }}>
            The scan signs in as each active user to read the files they own, and reads every shared drive as the admin. It can take
            several minutes on a large account.
          </Typography>
        </Alert>
      )}
      {error && <Alert severity="error" sx={{ mb: 2 }}>{error}</Alert>}
      {notice && (
        <Alert severity={notice.severity} sx={{ mb: 2 }} onClose={() => setNotice(null)}>
          {notice.text}
          {notice.details?.length > 0 && (
            <Box component="ul" sx={{ m: 0, mt: 0.5, pl: 2.5, maxHeight: 200, overflowY: 'auto' }}>
              {notice.details.map((line, index) => <li key={index}>{line}</li>)}
            </Box>
          )}
        </Alert>
      )}
      <ScanErrors scan={scan} />

      {summary && (
        <Box sx={{ display: 'grid', gap: 1.5, gridTemplateColumns: { xs: 'repeat(2, 1fr)', md: 'repeat(5, 1fr)' }, mb: 2 }}>
          <StatCard label="Sharing entries" value={summary.total} hint={`on ${summary.files} items`} />
          <StatCard label="External people" value={summary.external} color={summary.external ? 'warning.main' : undefined} />
          <StatCard label="Anyone with link" value={summary.anyone} color={summary.anyone ? 'error.main' : undefined} />
          <StatCard label="Internal" value={summary.internal} />
          <StatCard label="Items shared outside" value={summary.external_files} hint="external or link" />
        </Box>
      )}

      <Card sx={{ borderRadius: 2, boxShadow: 2 }}>
        <CardContent sx={{ p: { xs: 2, md: 3 } }}>
          <Tabs value={tab} onChange={(e, value) => setTab(value)} sx={{ mb: 2, borderBottom: 1, borderColor: 'divider' }}>
            <Tab value="shares" label="Shared items" />
            <Tab value="history" label="Removal history" />
          </Tabs>

          {tab === 'history' ? (
            <RevocationHistory key={notice?.text || 'history'} />
          ) : (
            <>
              <Box sx={{ display: 'grid', gap: 1.5, gridTemplateColumns: { xs: '1fr', md: '1.6fr 1fr 0.9fr 0.8fr auto' }, alignItems: 'center', mb: 1 }}>
                <TextField label="Search item, person, owner, domain…" size="small" value={search} onChange={(e) => setSearch(e.target.value)} />
                <TextField select label="Shared with" size="small" value={audience} onChange={(e) => setAudience(e.target.value)}>
                  <MenuItem value="outside">Outside the company (external + link)</MenuItem>
                  <MenuItem value="external">External people and domains</MenuItem>
                  <MenuItem value="anyone">Anyone with the link</MenuItem>
                  <MenuItem value="internal">Internal only</MenuItem>
                  <MenuItem value="all">Everyone</MenuItem>
                </TextField>
                <TextField select label="Location" size="small" value={location} onChange={(e) => setLocation(e.target.value)}>
                  <MenuItem value="all">Anywhere</MenuItem>
                  <MenuItem value="my_drive">My Drive</MenuItem>
                  <MenuItem value="shared_drive">Shared drives</MenuItem>
                </TextField>
                <TextField select label="Access" size="small" value={role} onChange={(e) => setRole(e.target.value)}>
                  <MenuItem value="">Any access</MenuItem>
                  {Object.entries(ROLE_LABELS).map(([value, label]) => (
                    <MenuItem key={value} value={value}>{label}</MenuItem>
                  ))}
                </TextField>
                <Button variant="outlined" startIcon={<ClearIcon />} onClick={reset} disabled={!hasFilters}>Clear</Button>
              </Box>
              <Stack direction={{ xs: 'column', sm: 'row' }} spacing={1} alignItems={{ sm: 'center' }} justifyContent="space-between" sx={{ mb: 1 }}>
                <Stack direction="row" spacing={2}>
                  <FormControlLabel
                    control={<Checkbox size="small" checked={includeInherited} onChange={(e) => setIncludeInherited(e.target.checked)} />}
                    label={<Typography variant="body2">Show access inherited from folders</Typography>}
                  />
                  <FormControlLabel
                    control={<Checkbox size="small" checked={includeRevoked} onChange={(e) => setIncludeRevoked(e.target.checked)} />}
                    label={<Typography variant="body2">Show removed</Typography>}
                  />
                </Stack>
                {canRevoke && (
                  <Button
                    variant="contained"
                    color="error"
                    size="small"
                    startIcon={revoking ? <CircularProgress size={14} color="inherit" /> : <PersonRemoveIcon />}
                    disabled={!selectedIds.length || Boolean(revoking)}
                    onClick={() => setConfirmRows(rows.filter((row) => selectedIds.includes(row.id)))}
                  >
                    {revoking ? `Removing ${revoking.done}/${revoking.total}…` : `Remove selected (${selectedIds.length})`}
                  </Button>
                )}
              </Stack>
              <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mb: 1 }}>
                {data?.total != null && `Showing ${rows.length} of ${data.total} sharing entries`}
                {data?.truncated && ' (narrow the filters to see the rest)'}
                {scan && ` · Last scan ${formatDateTime(scan.finished_at)}: ${scan.users_scanned} users, ${scan.shared_drives_scanned} shared drives`}
              </Typography>
              <Box sx={{ overflowX: 'auto' }}>
                <DataGrid
                  rows={rows}
                  columns={columns}
                  loading={loading}
                  autoHeight
                  checkboxSelection={canRevoke}
                  isRowSelectable={({ row }) => isSelectable(row)}
                  disableRowSelectionOnClick
                  rowSelectionModel={selection}
                  onRowSelectionModelChange={setSelection}
                  pageSizeOptions={[25, 50, 100]}
                  initialState={{ pagination: { paginationModel: { pageSize: 50 } } }}
                  localeText={{ noRowsLabel: scan ? 'Nothing matches these filters.' : 'Run a scan to see what is shared.' }}
                  sx={{ ...gridSx, minWidth: 1150, '& .MuiDataGrid-row': { cursor: 'default' } }}
                />
              </Box>
              <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mt: 1.5 }}>
                Each row is one person, group, domain or link setting with access to an item. Removing it takes effect in Google Drive at
                once; the owner can share again later. Access granted on a folder applies to everything inside it, so it is removed on the
                folder's row. Files owned by people outside the company can't be changed from here.
                {!canRevoke && ' Only super admins can remove access.'}
              </Typography>
            </>
          )}
        </CardContent>
      </Card>

      <Dialog open={Boolean(confirmRows)} onClose={() => setConfirmRows(null)} maxWidth="sm" fullWidth>
        <DialogTitle>Remove {confirmRows?.length === 1 ? 'this access' : `${confirmRows?.length} sharing entries`}?</DialogTitle>
        <DialogContent>
          <Typography variant="body2" sx={{ mb: 1.5 }}>
            Access is removed in Google Drive straight away. It can't be undone from the portal; the owner would have to share again.
          </Typography>
          <Box component="ul" sx={{ m: 0, pl: 2.5 }}>
            {(confirmRows || []).slice(0, 8).map((row) => (
              <li key={row.id}>
                <Typography variant="body2">
                  <b>{row.file_name || '(untitled)'}</b>: {sharedWithLabel(row)} ({ROLE_LABELS[row.role] || row.role})
                </Typography>
              </li>
            ))}
          </Box>
          {confirmRows?.length > 8 && (
            <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5 }}>
              …and {confirmRows.length - 8} more.
            </Typography>
          )}
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setConfirmRows(null)}>Cancel</Button>
          <Button variant="contained" color="error" onClick={() => revoke(confirmRows)}>
            Remove access
          </Button>
        </DialogActions>
      </Dialog>
    </Box>
  );
}

export default GoogleWorkspaceDriveSharing;
