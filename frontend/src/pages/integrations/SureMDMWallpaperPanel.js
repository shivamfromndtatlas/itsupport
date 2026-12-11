import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Alert,
  Box,
  Button,
  Card,
  CardContent,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControlLabel,
  Grid,
  IconButton,
  MenuItem,
  Stack,
  Switch,
  TextField,
  Tooltip,
  Typography,
} from '@mui/material';
import WallpaperIcon from '@mui/icons-material/Wallpaper';
import AddPhotoAlternateIcon from '@mui/icons-material/AddPhotoAlternate';
import DeleteIcon from '@mui/icons-material/Delete';
import LockIcon from '@mui/icons-material/Lock';
import RefreshIcon from '@mui/icons-material/Refresh';
import CheckCircleIcon from '@mui/icons-material/CheckCircle';
import api from '../../api/axios';
import SureMDMDevicePicker from './SureMDMDevicePicker';

const STYLES = [
  ['Fill', 'Fill — cover the screen, crop edges'],
  ['Fit', 'Fit — whole image, may leave bars'],
  ['Stretch', 'Stretch — distort to fit'],
  ['Center', 'Center — original size'],
  ['Tile', 'Tile — repeat'],
  ['Span', 'Span — across all monitors'],
];

const EMPTY_FORM = { name: '', style: 'Fill', lock: false, image: null };
const MAX_BYTES = 10 * 1024 * 1024;

const errorText = (err, fallback) => {
  const data = err.response?.data;
  if (!data) return fallback;
  if (data.detail) return data.detail;
  const first = Object.values(data)[0];
  return Array.isArray(first) ? first[0] : String(first || fallback);
};

function imageUrl(path) {
  if (!path) return '';
  if (/^https?:\/\//i.test(path)) return path;
  const host = process.env.REACT_APP_API_HOST || window.location.hostname || 'localhost';
  return `http://${host}:8000${path.startsWith('/') ? path : `/${path}`}`;
}

const isWindows = (device) => /windows/i.test(`${device.platform || ''} ${device.category || ''}`);

function SureMDMWallpaperPanel({ devices }) {
  const [wallpapers, setWallpapers] = useState([]);
  const [loading, setLoading] = useState(false);
  const [selectedId, setSelectedId] = useState(null);
  const [selectedIds, setSelectedIds] = useState([]);
  const [message, setMessage] = useState(null);
  const [dialogOpen, setDialogOpen] = useState(false);
  const [form, setForm] = useState(EMPTY_FORM);
  const [preview, setPreview] = useState('');
  const [saving, setSaving] = useState(false);
  const [applying, setApplying] = useState(false);
  const [statusByDevice, setStatusByDevice] = useState({});
  const [statusLoading, setStatusLoading] = useState(false);

  const windowsDevices = useMemo(() => devices.filter(isWindows), [devices]);
  const selected = wallpapers.find((w) => w.id === selectedId) || null;

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const { data } = await api.get('/integrations/suremdm-wallpapers/');
      const list = Array.isArray(data) ? data : data.results || [];
      setWallpapers(list);
      setSelectedId((current) => (list.some((w) => w.id === current) ? current : list[0]?.id ?? null));
    } catch (err) {
      setMessage({ severity: 'error', text: errorText(err, 'Failed to load wallpapers.') });
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  useEffect(() => {
    setStatusByDevice({});
  }, [selectedId]);

  // Free the preview's object URL when it changes or the panel goes away.
  useEffect(() => () => { if (preview) URL.revokeObjectURL(preview); }, [preview]);

  const openDialog = () => {
    setForm(EMPTY_FORM);
    setPreview('');
    setDialogOpen(true);
  };

  const handleFile = (event) => {
    const file = event.target.files?.[0] || null;
    event.target.value = '';
    if (!file) return;
    if (file.size > MAX_BYTES) {
      setMessage({ severity: 'error', text: 'The image must be 10 MB or smaller.' });
      return;
    }
    setForm((current) => ({
      ...current,
      image: file,
      name: current.name || file.name.replace(/\.[^.]+$/, ''),
    }));
    setPreview(URL.createObjectURL(file));
  };

  const handleSave = async () => {
    if (!form.image || !form.name.trim()) return;
    setSaving(true);
    try {
      const body = new FormData();
      body.append('name', form.name.trim());
      body.append('style', form.style);
      body.append('lock', form.lock ? 'true' : 'false');
      body.append('image', form.image);
      const { data } = await api.post('/integrations/suremdm-wallpapers/', body, {
        headers: { 'Content-Type': 'multipart/form-data' },
      });
      setDialogOpen(false);
      setMessage({ severity: 'success', text: `"${data.name}" is saved in SureMDM. Pick devices below and apply it.` });
      await load();
      setSelectedId(data.id);
    } catch (err) {
      setMessage({ severity: 'error', text: errorText(err, 'Failed to save the wallpaper.') });
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async (wallpaper) => {
    const ok = window.confirm(
      `Delete "${wallpaper.name}"? Its SureMDM job is deleted too. `
      + 'Devices that already have this wallpaper keep it.'
    );
    if (!ok) return;
    try {
      await api.delete(`/integrations/suremdm-wallpapers/${wallpaper.id}/`);
      setMessage({ severity: 'success', text: `"${wallpaper.name}" deleted.` });
      load();
    } catch (err) {
      setMessage({ severity: 'error', text: errorText(err, 'Failed to delete the wallpaper.') });
    }
  };

  const loadStatus = useCallback(async (deviceIds, jobId) => {
    if (!deviceIds.length || !jobId) return;
    setStatusLoading(true);
    try {
      const params = new URLSearchParams({ device_ids: deviceIds.join(','), job_id: jobId });
      const { data } = await api.get(`/integrations/suremdm/job-status/?${params.toString()}`);
      const next = {};
      (data?.results || []).forEach((row) => { next[row.suremdm_device_id] = row; });
      setStatusByDevice((current) => ({ ...current, ...next }));
    } catch (err) {
      setMessage({ severity: 'error', text: errorText(err, 'Failed to load the wallpaper status.') });
    } finally {
      setStatusLoading(false);
    }
  }, []);

  const handleApply = async () => {
    if (!selected || !selectedIds.length) return;
    const ok = window.confirm(
      `Set "${selected.name}" as the wallpaper on ${selectedIds.length} device(s)?`
      + (selected.lock ? ' Users will not be able to change it.' : '')
    );
    if (!ok) return;
    setApplying(true);
    setMessage(null);
    try {
      const { data } = await api.post('/integrations/suremdm/deploy/', {
        job_id: selected.suremdm_job_id,
        device_ids: selectedIds,
      });
      setMessage({
        severity: 'success',
        text: `${data?.message || 'Wallpaper queued.'} Signed-in users see it right away or after they sign in again.`,
      });
      await loadStatus(selectedIds.slice(0, 50), selected.suremdm_job_id);
    } catch (err) {
      setMessage({ severity: 'error', text: errorText(err, 'Failed to apply the wallpaper.') });
    } finally {
      setApplying(false);
    }
  };

  return (
    <Card sx={{ borderRadius: 2, boxShadow: 2 }}>
      <CardContent sx={{ p: 3 }}>
        <Stack direction="row" alignItems="center" spacing={1} sx={{ mb: 1 }}>
          <WallpaperIcon color="primary" />
          <Typography variant="h6" fontWeight={700}>Set Wallpaper</Typography>
        </Stack>
        <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
          Upload an image once, then set it as the desktop wallpaper on one Windows laptop, several, or a whole
          category. SureMDM copies the image to each device and applies it for every user on it.
        </Typography>

        {message && (
          <Alert severity={message.severity} onClose={() => setMessage(null)} sx={{ mb: 2 }}>
            {message.text}
          </Alert>
        )}

        <Typography variant="subtitle2" fontWeight={700} sx={{ mb: 1 }}>1. Choose a wallpaper</Typography>
        {loading && !wallpapers.length ? (
          <Box sx={{ py: 3, display: 'flex', justifyContent: 'center' }}><CircularProgress size={24} /></Box>
        ) : (
          <Grid container spacing={2} sx={{ mb: 3 }}>
            {wallpapers.map((wallpaper) => {
              const active = wallpaper.id === selectedId;
              return (
                <Grid key={wallpaper.id} size={{ xs: 12, sm: 6, md: 3 }}>
                  <Box
                    onClick={() => setSelectedId(wallpaper.id)}
                    sx={{
                      cursor: 'pointer',
                      borderRadius: 2,
                      overflow: 'hidden',
                      border: '2px solid',
                      borderColor: active ? 'primary.main' : 'divider',
                      position: 'relative',
                    }}
                  >
                    <Box
                      component="img"
                      src={imageUrl(wallpaper.image)}
                      alt={wallpaper.name}
                      sx={{ width: '100%', aspectRatio: '16 / 9', objectFit: 'cover', display: 'block', bgcolor: 'action.hover' }}
                    />
                    {active && (
                      <CheckCircleIcon color="primary" sx={{ position: 'absolute', top: 8, left: 8, bgcolor: 'background.paper', borderRadius: '50%' }} />
                    )}
                    <Box sx={{ p: 1, display: 'flex', alignItems: 'center', gap: 0.5 }}>
                      <Box sx={{ flex: 1, minWidth: 0 }}>
                        <Typography variant="body2" fontWeight={600} noWrap>{wallpaper.name}</Typography>
                        <Typography variant="caption" color="text.secondary">
                          {wallpaper.style}{wallpaper.lock ? ' · locked' : ''}
                        </Typography>
                      </Box>
                      {wallpaper.lock && (
                        <Tooltip title="Users cannot change it"><LockIcon fontSize="small" color="action" /></Tooltip>
                      )}
                      <Tooltip title="Delete">
                        <IconButton
                          size="small"
                          color="error"
                          onClick={(event) => { event.stopPropagation(); handleDelete(wallpaper); }}
                        >
                          <DeleteIcon fontSize="small" />
                        </IconButton>
                      </Tooltip>
                    </Box>
                  </Box>
                </Grid>
              );
            })}
            <Grid size={{ xs: 12, sm: 6, md: 3 }}>
              <Button
                variant="outlined"
                onClick={openDialog}
                startIcon={<AddPhotoAlternateIcon />}
                sx={{ width: '100%', height: '100%', minHeight: 140, borderStyle: 'dashed' }}
              >
                New wallpaper
              </Button>
            </Grid>
          </Grid>
        )}

        <Typography variant="subtitle2" fontWeight={700} sx={{ mb: 1 }}>2. Pick Windows devices</Typography>
        <SureMDMDevicePicker
          devices={windowsDevices}
          statusByDevice={statusByDevice}
          statusHeader="Wallpaper"
          onSelectedIdsChange={setSelectedIds}
        />

        <Stack
          direction={{ xs: 'column', sm: 'row' }}
          spacing={2}
          alignItems={{ xs: 'stretch', sm: 'center' }}
          justifyContent="space-between"
          sx={{ mt: 2 }}
        >
          <Typography variant="body2" color="text.secondary">
            {selected ? `"${selected.name}" · ` : 'No wallpaper chosen · '}
            {selectedIds.length} device(s) selected
          </Typography>
          <Stack direction="row" spacing={1}>
            <Button
              variant="outlined"
              onClick={() => loadStatus(selectedIds.slice(0, 50), selected?.suremdm_job_id)}
              disabled={!selected || !selectedIds.length || statusLoading}
              startIcon={statusLoading ? <CircularProgress size={16} /> : <RefreshIcon />}
            >
              Check status
            </Button>
            <Button
              variant="contained"
              onClick={handleApply}
              disabled={!selected || !selectedIds.length || applying}
              startIcon={applying ? <CircularProgress size={16} color="inherit" /> : <WallpaperIcon />}
            >
              Apply to {selectedIds.length || ''} device{selectedIds.length === 1 ? '' : 's'}
            </Button>
          </Stack>
        </Stack>
      </CardContent>

      <Dialog open={dialogOpen} onClose={() => !saving && setDialogOpen(false)} maxWidth="sm" fullWidth>
        <DialogTitle>New wallpaper</DialogTitle>
        <DialogContent sx={{ pt: '12px !important' }}>
          <Box
            component="label"
            sx={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              aspectRatio: '16 / 9',
              border: '2px dashed',
              borderColor: 'divider',
              borderRadius: 2,
              cursor: 'pointer',
              overflow: 'hidden',
              mb: 2,
              bgcolor: 'action.hover',
            }}
          >
            {preview ? (
              <Box component="img" src={preview} alt="Preview" sx={{ width: '100%', height: '100%', objectFit: 'cover' }} />
            ) : (
              <Stack alignItems="center" spacing={1} sx={{ color: 'text.secondary' }}>
                <AddPhotoAlternateIcon fontSize="large" />
                <Typography variant="body2">Choose a JPG, PNG or BMP (up to 10 MB)</Typography>
                <Typography variant="caption">1920 × 1080 or larger looks best</Typography>
              </Stack>
            )}
            <input type="file" hidden accept="image/jpeg,image/png,image/bmp" onChange={handleFile} />
          </Box>
          <TextField
            label="Name"
            size="small"
            fullWidth
            value={form.name}
            onChange={(e) => setForm({ ...form, name: e.target.value })}
            sx={{ mb: 2 }}
          />
          <TextField
            select
            label="Fit on screen"
            size="small"
            fullWidth
            value={form.style}
            onChange={(e) => setForm({ ...form, style: e.target.value })}
            sx={{ mb: 1 }}
          >
            {STYLES.map(([value, label]) => <MenuItem key={value} value={value}>{label}</MenuItem>)}
          </TextField>
          <FormControlLabel
            control={<Switch checked={form.lock} onChange={(e) => setForm({ ...form, lock: e.target.checked })} />}
            label="Lock it — users cannot change the wallpaper"
          />
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setDialogOpen(false)} disabled={saving}>Cancel</Button>
          <Button
            variant="contained"
            onClick={handleSave}
            disabled={saving || !form.image || !form.name.trim()}
            startIcon={saving ? <CircularProgress size={16} color="inherit" /> : null}
          >
            {saving ? 'Uploading to SureMDM…' : 'Save to SureMDM'}
          </Button>
        </DialogActions>
      </Dialog>
    </Card>
  );
}

export default SureMDMWallpaperPanel;
