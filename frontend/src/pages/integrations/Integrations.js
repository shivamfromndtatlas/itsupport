import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import {
  Alert,
  Box,
  Button,
  Card,
  CardContent,
  Chip,
  CircularProgress,
  Dialog,
  DialogContent,
  DialogTitle,
  Divider,
  Grid,
  Link,
  MenuItem,
  Paper,
  Stack,
  Tab,
  Tabs,
  TextField,
  Typography,
  useMediaQuery,
  useTheme,
} from '@mui/material';
import RefreshIcon from '@mui/icons-material/Refresh';
import ClearIcon from '@mui/icons-material/Clear';
import DevicesIcon from '@mui/icons-material/Devices';
import KeyIcon from '@mui/icons-material/Key';
import SaveIcon from '@mui/icons-material/Save';
import WifiTetheringIcon from '@mui/icons-material/WifiTethering';
import AccessTimeIcon from '@mui/icons-material/AccessTime';
import PersonIcon from '@mui/icons-material/Person';
import LocationOnIcon from '@mui/icons-material/LocationOn';
import OpenInNewIcon from '@mui/icons-material/OpenInNew';
import PictureAsPdfIcon from '@mui/icons-material/PictureAsPdf';
import { DataGrid } from '@mui/x-data-grid';
import api from '../../api/axios';
import { useAuth } from '../../context/AuthContext';
import { exportActiveTimeReportPdf } from './activeTimeReportPdf';
import TrellixPanel from './TrellixPanel';
import SynthesiaPanel from './SynthesiaPanel';
import SureMDMDeployPanel from './SureMDMDeployPanel';
import SureMDMWallpaperPanel from './SureMDMWallpaperPanel';
import TeamViewerPanel from './TeamViewerPanel';
import DellSupportPanel from './DellSupportPanel';

const EMPTY_FORM = {
  base_url: 'https://suremdm.42gears.com/api',
  username: '',
  password: '',
  api_key: '',
  is_active: true,
};

const SUMMARY_FIELDS = [
  ['Device Name', 'name'],
  ['Serial Number', 'serial_number'],
  ['System Tag', 'system_tag'],
  ['MDM Device ID', 'suremdm_device_id'],
  ['Category', 'category'],
  ['Platform', 'platform'],
  ['Model', 'model'],
  ['Manufacturer', 'manufacturer'],
  ['Processor', 'processor'],
  ['RAM', 'ram'],
  ['Storage', 'storage'],
  ['Last Seen', 'last_seen'],
];

const formatFieldLabel = (key) =>
  String(key)
    .replace(/[_-]+/g, ' ')
    .replace(/([a-z0-9])([A-Z])/g, '$1 $2')
    .replace(/\s+/g, ' ')
    .trim()
    .replace(/^./, (char) => char.toUpperCase());

const formatFieldValue = (value) => {
  if (value === null || value === undefined || value === '') return '—';
  if (typeof value === 'boolean') return value ? 'Yes' : 'No';
  if (typeof value === 'object') return JSON.stringify(value);
  return String(value);
};

const flattenObject = (value, prefix = '') => {
  if (!value || typeof value !== 'object') return [];

  if (Array.isArray(value)) {
    return value.flatMap((item, index) => flattenObject(item, `${prefix}[${index}]`));
  }

  return Object.entries(value).flatMap(([key, nested]) => {
    const path = prefix ? `${prefix}.${key}` : key;
    if (nested && typeof nested === 'object') {
      const nestedRows = flattenObject(nested, path);
      return nestedRows.length ? nestedRows : [{ label: path, value: nested }];
    }
    return [{ label: path, value: nested }];
  });
};

const formatIndianDateTime = (value) => {
  if (!value) return '—';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  return new Intl.DateTimeFormat('en-IN', {
    day: '2-digit',
    month: '2-digit',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: true,
  }).format(date);
};

const formatActiveDuration = (value) => {
  const totalMinutes = Number(value || 0);
  if (Number.isNaN(totalMinutes) || totalMinutes < 0) return '0 hours 0 minutes';
  const hours = Math.floor(totalMinutes / 60);
  const minutes = Math.round(totalMinutes % 60);
  return `${hours} hours ${minutes} minutes`;
};

const formatCoordinates = (lat, lng) => {
  if (lat === null || lat === undefined || lng === null || lng === undefined) return '—';
  return `${Number(lat).toFixed(6)}, ${Number(lng).toFixed(6)}`;
};

const MapLink = ({ url, lat, lng }) => {
  if (!url) return <Typography variant="body2" color="text.secondary">No fix</Typography>;
  return (
    <Link href={url} target="_blank" rel="noopener noreferrer" sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.5, fontWeight: 600 }}>
      {formatCoordinates(lat, lng)}
      <OpenInNewIcon sx={{ fontSize: 14 }} />
    </Link>
  );
};

const buildRawRows = (device) => {
  const normalized = Object.entries(device || {})
    .filter(([key]) => !['id', 'raw', 'platform_model'].includes(key))
    .map(([key, value]) => ({ label: formatFieldLabel(key), value }));
  const raw = flattenObject(device?.raw || {}).map(({ label, value }) => ({
    label: formatFieldLabel(label),
    value,
  }));

  const seen = new Set();
  return [...normalized, ...raw].filter(({ label, value }) => {
    const rowKey = `${label}:${formatFieldValue(value)}`;
    if (seen.has(rowKey)) return false;
    seen.add(rowKey);
    return value !== null && value !== undefined && value !== '';
  });
};

function SureMDMPanel() {
  const theme = useTheme();
  const fullScreen = useMediaQuery(theme.breakpoints.down('sm'));
  const { user } = useAuth();
  const [form, setForm] = useState(EMPTY_FORM);
  const [connection, setConnection] = useState(null);
  const [devices, setDevices] = useState([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [message, setMessage] = useState(null);
  const [selectedCategory, setSelectedCategory] = useState('all');
  const [selectedPlatform, setSelectedPlatform] = useState('all');
  const [deviceSearch, setDeviceSearch] = useState('');
  const [selectedDevice, setSelectedDevice] = useState(null);
  const today = new Date().toISOString().slice(0, 10);
  const [activeTimeRange, setActiveTimeRange] = useState({ start_date: today, end_date: today });
  const [activeTimeRows, setActiveTimeRows] = useState([]);
  const [activeTimeSummary, setActiveTimeSummary] = useState(null);
  const [activeTimeLoading, setActiveTimeLoading] = useState(false);
  const [activeTimeSearched, setActiveTimeSearched] = useState(false);
  const [employees, setEmployees] = useState([]);
  const [selectedEmployeeId, setSelectedEmployeeId] = useState('');
  const [locations, setLocations] = useState([]);
  const [locationsSummary, setLocationsSummary] = useState(null);
  const [locationsLoading, setLocationsLoading] = useState(false);
  const [locationHistoryRange, setLocationHistoryRange] = useState({ start_date: today, end_date: today });
  const [locationHistoryEmployeeId, setLocationHistoryEmployeeId] = useState('');
  const [locationHistoryRows, setLocationHistoryRows] = useState([]);
  const [locationHistorySummary, setLocationHistorySummary] = useState(null);
  const [locationHistoryLoading, setLocationHistoryLoading] = useState(false);
  const [locationHistorySearched, setLocationHistorySearched] = useState(false);

  const showMessage = (severity, text) => setMessage({ severity, text });

  const loadConnection = useCallback(async () => {
    setLoading(true);
    try {
      const res = await api.get('/integrations/suremdm/connection/');
      if (res.data?.configured) {
        setConnection(res.data);
        setForm({
          base_url: res.data.base_url || EMPTY_FORM.base_url,
          username: res.data.username || '',
          password: '',
          api_key: '',
          is_active: res.data.is_active ?? true,
        });
      }
    } catch (err) {
      showMessage('error', 'Failed to load SureMDM connection.');
    } finally {
      setLoading(false);
    }
  }, []);

  const loadDevices = async () => {
    try {
      const res = await api.get('/integrations/suremdm/devices/?limit=500');
      setDevices((res.data?.results || []).map((device, index) => ({
        id: device.suremdm_device_id || index,
        ...device,
        platform_model: [device.platform, device.model].filter(Boolean).join(' / '),
      })));
    } catch (err) {
      setDevices([]);
    }
  };

  const loadEmployees = async () => {
    try {
      const res = await api.get('/employees/?scope=allocatable');
      setEmployees(res.data || []);
    } catch (err) {
      setEmployees([]);
    }
  };

  const loadActiveTime = async (range = activeTimeRange, employeeId = selectedEmployeeId) => {
    setActiveTimeLoading(true);
    try {
      const params = new URLSearchParams(range);
      if (employeeId) params.set('employee_id', employeeId);
      const res = await api.get(`/integrations/suremdm/active-time/?${params.toString()}`);
      setActiveTimeRows((res.data?.results || []).map((row, index) => ({
        row_key: `${row.date || 'no-date'}-${row.asset_id || row.suremdm_device_id || row.serial_number || row.name || index}-${row.active_from || index}`,
        ...row,
      })));
      setActiveTimeSummary(res.data || null);
    } catch (err) {
      setActiveTimeRows([]);
      setActiveTimeSummary(null);
    } finally {
      setActiveTimeLoading(false);
    }
  };

  const loadLocations = async () => {
    setLocationsLoading(true);
    try {
      const res = await api.get('/integrations/suremdm/locations/?limit=500');
      setLocations((res.data?.results || []).map((row, index) => ({
        id: row.suremdm_device_id || index,
        ...row,
      })));
      setLocationsSummary(res.data || null);
    } catch (err) {
      setLocations([]);
      setLocationsSummary(null);
    } finally {
      setLocationsLoading(false);
    }
  };

  const loadLocationHistory = async (range = locationHistoryRange, employeeId = locationHistoryEmployeeId) => {
    setLocationHistoryLoading(true);
    try {
      const params = new URLSearchParams(range);
      if (employeeId) params.set('employee_id', employeeId);
      const res = await api.get(`/integrations/suremdm/location-history/?${params.toString()}`);
      setLocationHistoryRows((res.data?.results || []).map((row, index) => ({
        row_key: `${row.suremdm_device_id || 'device'}-${row.recorded_at || index}`,
        ...row,
      })));
      setLocationHistorySummary(res.data || null);
    } catch (err) {
      setLocationHistoryRows([]);
      setLocationHistorySummary(null);
    } finally {
      setLocationHistoryLoading(false);
    }
  };

  useEffect(() => {
    loadConnection();
    loadEmployees();
  }, [loadConnection]);

  useEffect(() => {
    if (connection?.last_test_status === 'success') {
      loadDevices();
      loadLocations();
    }
  }, [connection]);

  useEffect(() => {
    if (locationHistorySearched && connection?.last_test_status === 'success') {
      loadLocationHistory(locationHistoryRange, locationHistoryEmployeeId);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [locationHistoryRange.start_date, locationHistoryRange.end_date, locationHistoryEmployeeId]);

  useEffect(() => {
    if (activeTimeSearched && connection?.last_test_status === 'success') {
      loadActiveTime(activeTimeRange, selectedEmployeeId);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeTimeRange.start_date, activeTimeRange.end_date, selectedEmployeeId]);

  const handleViewActiveTime = () => {
    setActiveTimeSearched(true);
    loadActiveTime(activeTimeRange, selectedEmployeeId);
  };

  const handleViewLocationHistory = () => {
    setLocationHistorySearched(true);
    loadLocationHistory(locationHistoryRange, locationHistoryEmployeeId);
  };

  const handleSave = async () => {
    setSaving(true);
    try {
      const payload = { ...form };
      const res = await api.post('/integrations/suremdm/connection/', payload);
      setConnection(res.data);
      setForm({ ...form, password: '', api_key: '' });
      showMessage('success', 'SureMDM connection saved.');
    } catch (err) {
      showMessage('error', err.response?.data?.detail || 'Failed to save SureMDM connection.');
    } finally {
      setSaving(false);
    }
  };

  const hasUnsavedSecret = Boolean(form.password || form.api_key);

  const handleTest = async () => {
    setTesting(true);
    try {
      const res = await api.post('/integrations/suremdm/test/');
      await loadConnection();
      showMessage('success', res.data?.message || 'Connected to SureMDM successfully.');
    } catch (err) {
      await loadConnection();
      showMessage('error', err.response?.data?.message || err.response?.data?.detail || 'SureMDM connection test failed.');
    } finally {
      setTesting(false);
    }
  };

  const handleRefresh = async () => {
    await loadConnection();
    await loadEmployees();
    await loadDevices();
    await loadLocations();
    if (activeTimeSearched) {
      await loadActiveTime();
    }
    if (locationHistorySearched) {
      await loadLocationHistory();
    }
  };

  const activeTimeColumns = [
    { field: 'date', headerName: 'Date', flex: 0.8, minWidth: 115 },
    { field: 'name', headerName: 'Device', flex: 1, minWidth: 130 },
    { field: 'serial_number', headerName: 'Serial Number', flex: 1, minWidth: 135 },
    { field: 'category', headerName: 'Category', flex: 1, minWidth: 135 },
    {
      field: 'active_from',
      headerName: 'Active From',
      flex: 1,
      minWidth: 170,
      renderCell: ({ value }) => <Typography variant="body2">{formatIndianDateTime(value)}</Typography>,
    },
    {
      field: 'logged_off_at',
      headerName: 'Logged Off At',
      flex: 1,
      minWidth: 170,
      renderCell: ({ value }) => <Typography variant="body2">{formatIndianDateTime(value)}</Typography>,
    },
    {
      field: 'active_minutes',
      headerName: 'Session Duration',
      flex: 0.9,
      minWidth: 160,
      renderCell: ({ value }) => <Typography variant="body2">{formatActiveDuration(value)}</Typography>,
    },
    {
      field: 'day_active_minutes',
      headerName: 'Daily Total',
      flex: 0.9,
      minWidth: 140,
      renderCell: ({ value }) => <Typography variant="body2">{formatActiveDuration(value)}</Typography>,
    },
    { field: 'activity_source', headerName: 'Source', flex: 0.8, minWidth: 110 },
  ];

  const addressColumn = {
    field: 'address',
    headerName: 'Address',
    flex: 1.6,
    minWidth: 240,
    renderCell: ({ row, value }) => {
      if (!value) {
        return <Typography variant="body2" color="text.secondary">{row.has_location ? 'Address unavailable' : '—'}</Typography>;
      }
      return (
        <Box sx={{ py: 0.5 }}>
          <Typography variant="body2" sx={{ whiteSpace: 'normal', lineHeight: 1.35 }}>{value}</Typography>
          {row.address_source === 'geocoded' && (
            <Typography variant="caption" color="text.secondary">Approx. (OpenStreetMap)</Typography>
          )}
        </Box>
      );
    },
  };
  const accuracyColumn = {
    field: 'accuracy_m',
    headerName: 'Accuracy',
    flex: 0.6,
    minWidth: 100,
    renderCell: ({ value }) => <Typography variant="body2">{value ? `±${Math.round(value)} m` : '—'}</Typography>,
  };
  const coordinatesColumn = {
    field: 'coordinates',
    headerName: 'Coordinates',
    flex: 1,
    minWidth: 185,
    sortable: false,
    renderCell: ({ row }) => <MapLink url={row.map_url} lat={row.latitude} lng={row.longitude} />,
  };
  const reportedAtColumn = {
    field: 'recorded_at',
    headerName: 'Reported At',
    flex: 1,
    minWidth: 170,
    renderCell: ({ value }) => <Typography variant="body2">{formatIndianDateTime(value)}</Typography>,
  };
  const sourceColumn = {
    field: 'location_mode',
    headerName: 'Source',
    flex: 0.6,
    minWidth: 95,
    renderCell: ({ value }) => <Typography variant="body2">{value || '—'}</Typography>,
  };
  const speedColumn = {
    field: 'speed_mps',
    headerName: 'Speed',
    flex: 0.6,
    minWidth: 95,
    renderCell: ({ value }) => (
      <Typography variant="body2">{value === null || value === undefined ? '—' : `${(value * 3.6).toFixed(1)} km/h`}</Typography>
    ),
  };

  const lastLocationColumns = [
    { field: 'name', headerName: 'Device', flex: 1, minWidth: 150, valueGetter: (value, row) => row.name || row.serial_number || row.suremdm_device_id },
    { field: 'serial_number', headerName: 'Serial Number', flex: 0.9, minWidth: 130 },
    { field: 'category', headerName: 'MDM Category', flex: 0.9, minWidth: 130 },
    { field: 'platform', headerName: 'Platform', flex: 0.7, minWidth: 110 },
    coordinatesColumn,
    addressColumn,
    accuracyColumn,
    sourceColumn,
    reportedAtColumn,
  ];

  const locationHistoryColumns = [
    reportedAtColumn,
    { field: 'name', headerName: 'Device', flex: 1, minWidth: 140, valueGetter: (value, row) => row.name || row.serial_number || row.suremdm_device_id },
    coordinatesColumn,
    addressColumn,
    accuracyColumn,
    sourceColumn,
    speedColumn,
  ];

  const activeEmployees = employees.filter((employee) => employee.status === 'active');
  const selectedEmployee = employees.find((employee) => String(employee.id) === String(selectedEmployeeId));
  const locationHistoryEmployee = employees.find(
    (employee) => String(employee.id) === String(locationHistoryEmployeeId)
  );
  const lastKnownLocationForSelected = selectedDevice
    ? locations.find((row) => String(row.suremdm_device_id) === String(selectedDevice.suremdm_device_id))
    : null;

  const columns = [
    {
      field: 'name',
      headerName: 'Device',
      flex: 1,
      minWidth: 180,
      renderCell: ({ row, value }) => (
        <Button
          variant="text"
          size="small"
          onClick={() => setSelectedDevice(row)}
          sx={{
            justifyContent: 'flex-start',
            minWidth: 0,
            p: 0,
            color: 'text.primary',
            fontWeight: 700,
            textTransform: 'none',
            '&:hover': { color: 'primary.main', backgroundColor: 'transparent' },
          }}
        >
          <Typography variant="body2" noWrap fontWeight={700}>
            {value || row.serial_number || row.suremdm_device_id || 'Unnamed device'}
          </Typography>
        </Button>
      ),
    },
    { field: 'serial_number', headerName: 'Serial Number', flex: 1, minWidth: 160 },
    { field: 'category', headerName: 'MDM Category', flex: 1, minWidth: 150 },
    { field: 'platform_model', headerName: 'Platform / Model', flex: 1, minWidth: 180 },
    { field: 'last_seen', headerName: 'Last Seen', flex: 1, minWidth: 180 },
  ];

  const categoryCounts = devices.reduce((counts, device) => {
    const category = device.category || 'Uncategorized';
    counts[category] = (counts[category] || 0) + 1;
    return counts;
  }, {});
  const categories = Object.entries(categoryCounts).sort(([a], [b]) => a.localeCompare(b));
  const platformOptions = useMemo(
    () => Array.from(new Set(devices.map((device) => device.platform).filter(Boolean))).sort(),
    [devices]
  );
  const filteredDevices = useMemo(() => {
    const query = deviceSearch.trim().toLowerCase();
    return devices.filter((device) => {
      const category = device.category || 'Uncategorized';
      const matchesCategory = selectedCategory === 'all' || category === selectedCategory;
      const matchesPlatform = selectedPlatform === 'all' || device.platform === selectedPlatform;
      const matchesSearch =
        !query ||
        [
          device.name,
          device.serial_number,
          device.category,
          device.platform_model,
          device.last_seen,
        ]
          .filter(Boolean)
          .some((value) => String(value).toLowerCase().includes(query));

      return matchesCategory && matchesPlatform && matchesSearch;
    });
  }, [devices, selectedCategory, selectedPlatform, deviceSearch]);

  const hasActiveFilters = selectedCategory !== 'all' || selectedPlatform !== 'all' || deviceSearch.trim();
  const selectedDeviceRows = useMemo(() => buildRawRows(selectedDevice), [selectedDevice]);
  const resetFilters = () => {
    setSelectedCategory('all');
    setSelectedPlatform('all');
    setDeviceSearch('');
  };

  if (loading) {
    return (
      <Box sx={{ display: 'flex', justifyContent: 'center', py: 8 }}>
        <CircularProgress />
      </Box>
    );
  }

  return (
    <Box>
      {message && (
        <Alert severity={message.severity} onClose={() => setMessage(null)} sx={{ mb: 2 }}>
          {message.text}
        </Alert>
      )}

      <Grid container spacing={3}>
        <Grid item xs={12} md={5}>
          <Card sx={{ borderRadius: 2, boxShadow: 2 }}>
            <CardContent sx={{ p: 3 }}>
              <Stack direction="row" alignItems="center" spacing={1} sx={{ mb: 2 }}>
                <KeyIcon color="primary" />
                <Typography variant="h6" fontWeight={700}>
                  SureMDM
                </Typography>
              </Stack>

              <Stack spacing={2}>
                <TextField
                  label="SureMDM URL"
                  value={form.base_url}
                  onChange={(e) => setForm({ ...form, base_url: e.target.value })}
                  helperText="You can paste your console URL; the portal will use the matching /api endpoint."
                  fullWidth
                />
                <TextField
                  label="Username"
                  value={form.username}
                  onChange={(e) => setForm({ ...form, username: e.target.value })}
                  fullWidth
                />
                <TextField
                  label={connection?.has_password ? 'Password (saved)' : 'Password'}
                  type="password"
                  value={form.password}
                  onChange={(e) => setForm({ ...form, password: e.target.value })}
                  helperText={connection?.has_password ? 'Leave blank to keep the saved password, or type a new one and save.' : ''}
                  fullWidth
                />
                <TextField
                  label={connection?.has_api_key ? 'API Key (saved)' : 'API Key'}
                  type="password"
                  value={form.api_key}
                  onChange={(e) => setForm({ ...form, api_key: e.target.value })}
                  helperText={connection?.has_api_key ? 'Leave blank to keep the saved API key, or type a new one and save.' : ''}
                  fullWidth
                />

                {connection?.last_test_status && (
                  <Alert severity={connection.last_test_status === 'success' ? 'success' : 'warning'}>
                    {connection.last_test_message}
                  </Alert>
                )}

                <Stack direction={{ xs: 'column', sm: 'row' }} spacing={1}>
                  <Button
                    variant="contained"
                    startIcon={<SaveIcon />}
                    onClick={handleSave}
                    disabled={saving}
                  >
                    Save
                  </Button>
                  <Button
                    variant="outlined"
                    startIcon={<WifiTetheringIcon />}
                    onClick={handleTest}
                    disabled={testing || !connection || hasUnsavedSecret}
                  >
                    Test
                  </Button>
                </Stack>
              </Stack>
              {hasUnsavedSecret && (
                <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mt: 1.5 }}>
                  Save the updated password or API key before testing the connection.
                </Typography>
              )}
            </CardContent>
          </Card>
        </Grid>

        <Grid item xs={12} md={7}>
          <Card sx={{ borderRadius: 2, boxShadow: 2 }}>
            <CardContent sx={{ p: 3 }}>
              <Stack direction="row" alignItems="center" justifyContent="space-between" sx={{ mb: 2 }}>
                <Typography variant="h6" fontWeight={700}>
                  SureMDM Devices
                </Typography>
                <Button variant="outlined" size="small" startIcon={<RefreshIcon />} onClick={handleRefresh}>
                  Refresh
                </Button>
              </Stack>
              {categories.length > 0 && (
                <Stack direction="row" spacing={1} useFlexGap flexWrap="wrap" sx={{ mb: 2 }}>
                  <Chip
                    label={`All: ${devices.length}`}
                    size="small"
                    color="primary"
                    variant={selectedCategory === 'all' ? 'filled' : 'outlined'}
                    onClick={() => setSelectedCategory('all')}
                  />
                  {categories.map(([category, count]) => (
                    <Chip
                      key={category}
                      label={`${category}: ${count}`}
                      size="small"
                      color="primary"
                      variant={selectedCategory === category ? 'filled' : 'outlined'}
                      onClick={() => setSelectedCategory(category)}
                    />
                  ))}
                </Stack>
              )}
              <Grid container spacing={2} alignItems="center" sx={{ mb: 2 }}>
                <Grid item xs={12} sm={4}>
                  <TextField
                    select
                    label="MDM Category"
                    size="small"
                    fullWidth
                    value={selectedCategory}
                    onChange={(e) => setSelectedCategory(e.target.value)}
                  >
                    <MenuItem value="all">All categories</MenuItem>
                    {categories.map(([category]) => (
                      <MenuItem key={category} value={category}>
                        {category}
                      </MenuItem>
                    ))}
                  </TextField>
                </Grid>
                <Grid item xs={12} sm={4}>
                  <TextField
                    select
                    label="Platform"
                    size="small"
                    fullWidth
                    value={selectedPlatform}
                    onChange={(e) => setSelectedPlatform(e.target.value)}
                  >
                    <MenuItem value="all">All platforms</MenuItem>
                    {platformOptions.map((platform) => (
                      <MenuItem key={platform} value={platform}>
                        {platform}
                      </MenuItem>
                    ))}
                  </TextField>
                </Grid>
                <Grid item xs={12} sm={4}>
                  <Stack direction="row" spacing={1}>
                    <TextField
                      label="Search devices"
                      size="small"
                      fullWidth
                      value={deviceSearch}
                      onChange={(e) => setDeviceSearch(e.target.value)}
                    />
                    <Button
                      variant="outlined"
                      startIcon={<ClearIcon />}
                      onClick={resetFilters}
                      disabled={!hasActiveFilters}
                    >
                      Clear
                    </Button>
                  </Stack>
                </Grid>
              </Grid>
              <Box sx={{ overflowX: 'auto', WebkitOverflowScrolling: 'touch' }}>
                <DataGrid
                  rows={filteredDevices}
                  columns={columns}
                  autoHeight
                  onRowClick={({ row }) => setSelectedDevice(row)}
                  pageSizeOptions={[10, 25]}
                  initialState={{ pagination: { paginationModel: { pageSize: 10 } } }}
                  sx={{
                    border: 'none',
                    minWidth: 500,
                    fontSize: 13.5,
                    '& .MuiDataGrid-row': { cursor: 'pointer' },
                    '& .MuiDataGrid-columnHeaders': { backgroundColor: '#F8FAFC', borderBottom: '1px solid #E2E8F0' },
                    '& .MuiDataGrid-columnHeaderTitle': { fontWeight: 700, fontSize: 12, color: '#64748B', textTransform: 'uppercase', letterSpacing: '0.05em' },
                    '& .MuiDataGrid-row:hover': { backgroundColor: '#F8FAFC' },
                    '& .MuiDataGrid-cell': { borderBottom: '1px solid #F1F5F9', '&:focus': { outline: 'none' }, '&:focus-within': { outline: 'none' } },
                    '& .MuiDataGrid-footerContainer': { borderTop: '1px solid #E2E8F0', backgroundColor: '#F8FAFC' },
                    '& .MuiDataGrid-columnSeparator': {
                      color: '#E2E8F0',
                      '&:hover': { color: '#6366F1' },
                    },
                  }}
                />
              </Box>
            </CardContent>
          </Card>
        </Grid>

        <Grid item xs={12}>
          <SureMDMDeployPanel devices={devices} />
        </Grid>

        <Grid item xs={12}>
          <SureMDMWallpaperPanel devices={devices} />
        </Grid>

        <Grid item xs={12}>
          <Card sx={{ borderRadius: 2, boxShadow: 2 }}>
            <CardContent sx={{ p: 3 }}>
              <Stack direction="row" alignItems="center" justifyContent="space-between" sx={{ mb: 2 }}>
                <Stack direction="row" alignItems="center" spacing={1}>
                  <AccessTimeIcon color="primary" />
                  <Typography variant="h6" fontWeight={700}>
                    Daily Active Time
                  </Typography>
                </Stack>
                {activeTimeSearched && (
                  <Stack direction="row" spacing={1}>
                    <Button
                      variant="outlined"
                      size="small"
                      onClick={handleViewActiveTime}
                      disabled={activeTimeLoading}
                    >
                      Refresh active time
                    </Button>
                    <Button
                      variant="contained"
                      size="small"
                      startIcon={<PictureAsPdfIcon />}
                      onClick={() => exportActiveTimeReportPdf({
                        rows: activeTimeRows,
                        summary: activeTimeSummary,
                        employee: selectedEmployee,
                        generatedBy: user?.full_name || user?.email,
                      })}
                      disabled={activeTimeLoading || !activeTimeSummary}
                    >
                      Export PDF
                    </Button>
                  </Stack>
                )}
              </Stack>

              <Grid container spacing={2} sx={{ mb: 2 }}>
                <Grid item xs={12} sm={4}>
                  <TextField
                    select
                    label="Select user"
                    size="small"
                    fullWidth
                    value={selectedEmployeeId}
                    onChange={(e) => setSelectedEmployeeId(e.target.value)}
                  >
                    <MenuItem value="">All users</MenuItem>
                    {activeEmployees.map((employee) => (
                      <MenuItem key={employee.id} value={employee.id}>
                        {employee.full_name || employee.employee_id}
                      </MenuItem>
                    ))}
                  </TextField>
                </Grid>
                <Grid item xs={12} sm={3}>
                  <TextField
                    label="Start date"
                    type="date"
                    size="small"
                    fullWidth
                    InputLabelProps={{ shrink: true }}
                    value={activeTimeRange.start_date}
                    onChange={(e) => setActiveTimeRange((prev) => ({ ...prev, start_date: e.target.value }))}
                  />
                </Grid>
                <Grid item xs={12} sm={3}>
                  <TextField
                    label="End date"
                    type="date"
                    size="small"
                    fullWidth
                    InputLabelProps={{ shrink: true }}
                    value={activeTimeRange.end_date}
                    onChange={(e) => setActiveTimeRange((prev) => ({ ...prev, end_date: e.target.value }))}
                  />
                </Grid>
                <Grid item xs={12} sm={2}>
                  <Button
                    variant="contained"
                    fullWidth
                    sx={{ height: '40px' }}
                    onClick={handleViewActiveTime}
                    disabled={activeTimeLoading}
                  >
                    View
                  </Button>
                </Grid>
              </Grid>

              {!activeTimeSearched ? (
                <Paper variant="outlined" sx={{ p: 3, bgcolor: 'grey.50', textAlign: 'center' }}>
                  <Typography variant="body2" color="text.secondary">
                    Choose a user, then a date range, and click "View" to see the activity report.
                  </Typography>
                </Paper>
              ) : (
                <>
                  <Paper variant="outlined" sx={{ p: 2, mb: 2, bgcolor: 'grey.50' }}>
                    <Stack direction="row" alignItems="center" spacing={1}>
                      <PersonIcon color="primary" />
                      <Typography fontWeight={700}>
                        {selectedEmployee ? `${selectedEmployee.full_name} (${selectedEmployee.employee_id})` : 'All users'}
                      </Typography>
                    </Stack>
                    <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5 }}>
                      {activeTimeSummary?.selected_asset?.asset_id
                        ? `Laptop: ${activeTimeSummary.selected_asset.asset_id}`
                        : 'Pick a user with an assigned laptop to see a device-specific activity report.'}
                    </Typography>
                  </Paper>

                  <Grid container spacing={2} sx={{ mb: 2 }}>
                    <Grid item xs={12} sm={4}>
                      <Paper variant="outlined" sx={{ p: 2 }}>
                        <Typography variant="caption" color="text.secondary">Total devices</Typography>
                        <Typography variant="h5" fontWeight={800}>{activeTimeSummary?.total_devices ?? '--'}</Typography>
                      </Paper>
                    </Grid>
                    <Grid item xs={12} sm={4}>
                      <Paper variant="outlined" sx={{ p: 2 }}>
                        <Typography variant="caption" color="text.secondary">Total active minutes</Typography>
                        <Typography variant="h5" fontWeight={800}>
                          {formatActiveDuration(activeTimeSummary?.total_active_minutes)}
                        </Typography>
                      </Paper>
                    </Grid>
                    <Grid item xs={12} sm={4}>
                      <Paper variant="outlined" sx={{ p: 2 }}>
                        <Typography variant="caption" color="text.secondary">Date range</Typography>
                        <Typography variant="h6" fontWeight={800}>
                          {activeTimeSummary?.start_date && activeTimeSummary?.end_date
                            ? `${activeTimeSummary.start_date} to ${activeTimeSummary.end_date}`
                            : '--'}
                        </Typography>
                      </Paper>
                    </Grid>
                  </Grid>

                  <Box sx={{ overflowX: 'auto', WebkitOverflowScrolling: 'touch' }}>
                    <DataGrid
                      rows={activeTimeRows}
                      columns={activeTimeColumns}
                      getRowId={(row) => row.row_key}
                      autoHeight
                      loading={activeTimeLoading}
                      pageSizeOptions={[10, 25]}
                      initialState={{ pagination: { paginationModel: { pageSize: 10 } } }}
                      sx={{
                        border: 'none',
                        minWidth: 700,
                        '& .MuiDataGrid-columnHeaders': { backgroundColor: '#F8FAFC', borderBottom: '1px solid #E2E8F0' },
                        '& .MuiDataGrid-row': { cursor: 'default' },
                      }}
                    />
                  </Box>
                </>
              )}
            </CardContent>
          </Card>
        </Grid>

        <Grid item xs={12}>
          <Card sx={{ borderRadius: 2, boxShadow: 2 }}>
            <CardContent sx={{ p: 3 }}>
              <Stack direction="row" alignItems="center" justifyContent="space-between" sx={{ mb: 2 }}>
                <Stack direction="row" alignItems="center" spacing={1}>
                  <LocationOnIcon color="primary" />
                  <Typography variant="h6" fontWeight={700}>
                    Device Locations
                  </Typography>
                </Stack>
                <Button
                  variant="outlined"
                  size="small"
                  startIcon={<RefreshIcon />}
                  onClick={loadLocations}
                  disabled={locationsLoading}
                >
                  Refresh locations
                </Button>
              </Stack>

              <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
                Last reported position of each managed device. Coordinates open in Google Maps. Devices show
                “No fix” until location tracking has been enabled for them in SureMDM. Addresses SureMDM
                couldn’t resolve are looked up from OpenStreetMap and marked “Approx.”.
              </Typography>

              <Grid container spacing={2} sx={{ mb: 2 }}>
                <Grid item xs={6} sm={4}>
                  <Paper variant="outlined" sx={{ p: 2 }}>
                    <Typography variant="caption" color="text.secondary">Devices with a location</Typography>
                    <Typography variant="h5" fontWeight={800}>
                      {locationsSummary ? `${locationsSummary.located_count} / ${locationsSummary.count}` : '--'}
                    </Typography>
                  </Paper>
                </Grid>
                <Grid item xs={6} sm={4}>
                  <Paper variant="outlined" sx={{ p: 2 }}>
                    <Typography variant="caption" color="text.secondary">Addresses geocoded</Typography>
                    <Typography variant="h5" fontWeight={800}>
                      {locationsSummary ? (locationsSummary.geocoded_count ?? 0) : '--'}
                    </Typography>
                  </Paper>
                </Grid>
              </Grid>

              <Box sx={{ overflowX: 'auto', WebkitOverflowScrolling: 'touch', mb: 4 }}>
                <DataGrid
                  rows={locations}
                  columns={lastLocationColumns}
                  autoHeight
                  loading={locationsLoading}
                  getRowHeight={() => 'auto'}
                  pageSizeOptions={[10, 25, 50]}
                  initialState={{ pagination: { paginationModel: { pageSize: 10 } } }}
                  sx={{
                    border: 'none',
                    minWidth: 700,
                    fontSize: 13.5,
                    '& .MuiDataGrid-cell': { py: 1 },
                    '& .MuiDataGrid-columnHeaders': { backgroundColor: '#F8FAFC', borderBottom: '1px solid #E2E8F0' },
                    '& .MuiDataGrid-row': { cursor: 'default' },
                  }}
                />
              </Box>

              <Divider sx={{ mb: 2 }} />
              <Typography variant="subtitle1" fontWeight={800} sx={{ mb: 1.5 }}>
                Location History
              </Typography>

              <Grid container spacing={2} sx={{ mb: 2 }}>
                <Grid item xs={12} sm={4}>
                  <TextField
                    select
                    label="Select user"
                    size="small"
                    fullWidth
                    value={locationHistoryEmployeeId}
                    onChange={(e) => setLocationHistoryEmployeeId(e.target.value)}
                  >
                    <MenuItem value="">All users</MenuItem>
                    {employees.map((employee) => (
                      <MenuItem key={employee.id} value={employee.id}>
                        {employee.full_name || employee.employee_id}
                      </MenuItem>
                    ))}
                  </TextField>
                </Grid>
                <Grid item xs={12} sm={3}>
                  <TextField
                    label="Start date"
                    type="date"
                    size="small"
                    fullWidth
                    InputLabelProps={{ shrink: true }}
                    value={locationHistoryRange.start_date}
                    onChange={(e) => setLocationHistoryRange((prev) => ({ ...prev, start_date: e.target.value }))}
                  />
                </Grid>
                <Grid item xs={12} sm={3}>
                  <TextField
                    label="End date"
                    type="date"
                    size="small"
                    fullWidth
                    InputLabelProps={{ shrink: true }}
                    value={locationHistoryRange.end_date}
                    onChange={(e) => setLocationHistoryRange((prev) => ({ ...prev, end_date: e.target.value }))}
                  />
                </Grid>
                <Grid item xs={12} sm={2}>
                  <Button
                    variant="contained"
                    fullWidth
                    sx={{ height: '40px' }}
                    onClick={handleViewLocationHistory}
                    disabled={locationHistoryLoading}
                  >
                    View
                  </Button>
                </Grid>
              </Grid>

              {!locationHistorySearched ? (
                <Paper variant="outlined" sx={{ p: 3, bgcolor: 'grey.50', textAlign: 'center' }}>
                  <Typography variant="body2" color="text.secondary">
                    Choose a user (or leave as “All users”) and a date range, then click “View” to see the
                    recorded location trail.
                  </Typography>
                </Paper>
              ) : (
                <>
                  <Paper variant="outlined" sx={{ p: 2, mb: 2, bgcolor: 'grey.50' }}>
                    <Stack direction="row" alignItems="center" spacing={1}>
                      <PersonIcon color="primary" />
                      <Typography fontWeight={700}>
                        {locationHistoryEmployee
                          ? `${locationHistoryEmployee.full_name} (${locationHistoryEmployee.employee_id})`
                          : 'All users'}
                      </Typography>
                    </Stack>
                    <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5 }}>
                      {locationHistorySummary?.selected_asset?.asset_id
                        ? `Laptop: ${locationHistorySummary.selected_asset.asset_id} • ${locationHistorySummary.total_points} points`
                        : `${locationHistorySummary?.total_points ?? 0} points across ${locationHistorySummary?.total_devices ?? 0} device(s)`}
                    </Typography>
                  </Paper>

                  <Box sx={{ overflowX: 'auto', WebkitOverflowScrolling: 'touch' }}>
                    <DataGrid
                      rows={locationHistoryRows}
                      columns={locationHistoryColumns}
                      getRowId={(row) => row.row_key}
                      autoHeight
                      loading={locationHistoryLoading}
                      getRowHeight={() => 'auto'}
                      pageSizeOptions={[10, 25, 50]}
                      initialState={{ pagination: { paginationModel: { pageSize: 25 } } }}
                      sx={{
                        border: 'none',
                        minWidth: 700,
                        '& .MuiDataGrid-cell': { py: 1 },
                        '& .MuiDataGrid-columnHeaders': { backgroundColor: '#F8FAFC', borderBottom: '1px solid #E2E8F0' },
                        '& .MuiDataGrid-row': { cursor: 'default' },
                      }}
                    />
                  </Box>
                </>
              )}
            </CardContent>
          </Card>
        </Grid>
      </Grid>

      <Dialog
        open={Boolean(selectedDevice)}
        onClose={() => setSelectedDevice(null)}
        maxWidth="lg"
        fullWidth
        fullScreen={fullScreen}
      >
        <DialogTitle>
          <Stack direction="row" alignItems="center" spacing={1.5}>
            <DevicesIcon color="primary" />
            <Box sx={{ minWidth: 0 }}>
              <Typography variant="h6" fontWeight={800} noWrap>
                {selectedDevice?.name || selectedDevice?.serial_number || 'MDM Device'}
              </Typography>
              <Typography variant="body2" color="text.secondary" noWrap>
                {selectedDevice?.category || 'Uncategorized'} - {[selectedDevice?.platform, selectedDevice?.model].filter(Boolean).join(' / ') || 'Platform unavailable'}
              </Typography>
            </Box>
          </Stack>
        </DialogTitle>
        <DialogContent dividers>
          <Grid container spacing={2} sx={{ mb: 3 }}>
            {SUMMARY_FIELDS.map(([label, key]) => (
              <Grid item xs={12} sm={6} md={4} key={key}>
                <Paper variant="outlined" sx={{ p: 1.5, borderRadius: 1, height: '100%' }}>
                  <Typography variant="caption" color="text.secondary" fontWeight={700}>
                    {label}
                  </Typography>
                  <Typography variant="body2" fontWeight={700} sx={{ mt: 0.5, wordBreak: 'break-word' }}>
                    {formatFieldValue(selectedDevice?.[key])}
                  </Typography>
                </Paper>
              </Grid>
            ))}
          </Grid>

          <Divider sx={{ mb: 2 }} />
          <Typography variant="subtitle1" fontWeight={800} sx={{ mb: 1.5 }}>
            Last Known Location
          </Typography>
          {lastKnownLocationForSelected?.has_location ? (
            <Grid container spacing={2} sx={{ mb: 3 }}>
              <Grid item xs={12} sm={6} md={4}>
                <Paper variant="outlined" sx={{ p: 1.5, borderRadius: 1, height: '100%' }}>
                  <Typography variant="caption" color="text.secondary" fontWeight={700}>Coordinates</Typography>
                  <Box sx={{ mt: 0.5 }}>
                    <MapLink
                      url={lastKnownLocationForSelected.map_url}
                      lat={lastKnownLocationForSelected.latitude}
                      lng={lastKnownLocationForSelected.longitude}
                    />
                  </Box>
                </Paper>
              </Grid>
              <Grid item xs={12} sm={6} md={4}>
                <Paper variant="outlined" sx={{ p: 1.5, borderRadius: 1, height: '100%' }}>
                  <Typography variant="caption" color="text.secondary" fontWeight={700}>Reported At</Typography>
                  <Typography variant="body2" fontWeight={700} sx={{ mt: 0.5 }}>
                    {formatIndianDateTime(lastKnownLocationForSelected.recorded_at)}
                  </Typography>
                </Paper>
              </Grid>
              <Grid item xs={12} sm={6} md={4}>
                <Paper variant="outlined" sx={{ p: 1.5, borderRadius: 1, height: '100%' }}>
                  <Typography variant="caption" color="text.secondary" fontWeight={700}>Accuracy</Typography>
                  <Typography variant="body2" fontWeight={700} sx={{ mt: 0.5 }}>
                    {lastKnownLocationForSelected.accuracy_m
                      ? `±${Math.round(lastKnownLocationForSelected.accuracy_m)} m`
                      : '—'}
                  </Typography>
                </Paper>
              </Grid>
              <Grid item xs={12}>
                <Paper variant="outlined" sx={{ p: 1.5, borderRadius: 1 }}>
                  <Typography variant="caption" color="text.secondary" fontWeight={700}>Address</Typography>
                  <Typography variant="body2" fontWeight={700} sx={{ mt: 0.5, wordBreak: 'break-word' }}>
                    {lastKnownLocationForSelected.address || '—'}
                  </Typography>
                </Paper>
              </Grid>
            </Grid>
          ) : (
            <Alert severity="info" sx={{ mb: 3 }}>
              No location reported for this device. Enable location tracking for it in SureMDM to start
              collecting positions.
            </Alert>
          )}

          <Divider sx={{ mb: 2 }} />
          <Stack direction="row" alignItems="center" justifyContent="space-between" sx={{ mb: 1.5 }}>
            <Typography variant="subtitle1" fontWeight={800}>
              Full MDM Payload
            </Typography>
            <Chip size="small" label={`${selectedDeviceRows.length} fields`} />
          </Stack>

          <Grid container spacing={1.25}>
            {selectedDeviceRows.map(({ label, value }, index) => (
              <Grid item xs={12} md={6} key={`${label}-${index}`}>
                <Box
                  sx={{
                    display: 'grid',
                    gridTemplateColumns: { xs: '1fr', sm: '190px 1fr' },
                    gap: 1,
                    p: 1.25,
                    border: '1px solid',
                    borderColor: 'divider',
                    borderRadius: 1,
                    bgcolor: index % 2 === 0 ? 'background.paper' : 'grey.50',
                  }}
                >
                  <Typography variant="caption" color="text.secondary" fontWeight={800} sx={{ wordBreak: 'break-word' }}>
                    {label}
                  </Typography>
                  <Typography variant="body2" sx={{ wordBreak: 'break-word', whiteSpace: 'pre-wrap' }}>
                    {formatFieldValue(value)}
                  </Typography>
                </Box>
              </Grid>
            ))}
          </Grid>
        </DialogContent>
      </Dialog>
    </Box>
  );
}

const INTEGRATION_TABS = ['suremdm', 'trellix', 'synthesia', 'teamviewer', 'dell'];

function Integrations() {
  const [searchParams, setSearchParams] = useSearchParams();
  const requestedTab = searchParams.get('tab');
  const tab = INTEGRATION_TABS.includes(requestedTab) ? requestedTab : 'suremdm';
  const setTab = (value) => setSearchParams({ tab: value }, { replace: true });

  return (
    <Box>
      <Tabs
        value={tab}
        onChange={(e, value) => setTab(value)}
        sx={{ mb: 3, borderBottom: 1, borderColor: 'divider' }}
      >
        <Tab value="suremdm" label="MDM (SureMDM)" />
        <Tab value="trellix" label="Endpoint Security (Trellix)" />
        <Tab value="synthesia" label="AI Video (Synthesia)" />
        <Tab value="teamviewer" label="Remote Access (TeamViewer)" />
        <Tab value="dell" label="Dell Warranty" />
      </Tabs>

      {tab === 'suremdm' && <SureMDMPanel />}
      {tab === 'trellix' && <TrellixPanel />}
      {tab === 'synthesia' && <SynthesiaPanel />}
      {tab === 'teamviewer' && <TeamViewerPanel />}
      {tab === 'dell' && <DellSupportPanel />}
    </Box>
  );
}

export default Integrations;
