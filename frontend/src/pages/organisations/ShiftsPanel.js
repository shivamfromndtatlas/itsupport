import React, { useEffect, useState } from 'react';
import {
  Alert,
  Box,
  Button,
  Chip,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Grid,
  IconButton,
  Paper,
  TextField,
  Tooltip,
  Typography,
} from '@mui/material';
import AddIcon from '@mui/icons-material/Add';
import EditIcon from '@mui/icons-material/Edit';
import DeleteIcon from '@mui/icons-material/Delete';
import AccessTimeIcon from '@mui/icons-material/AccessTime';
import api from '../../api/axios';
import { describeShift } from './shiftTime';

const EMPTY_FORM = { name: '', start_time_ist: '', end_time_ist: '' };

const toTimeInput = (value) => (value ? String(value).slice(0, 5) : '');

function errorText(error, fallback) {
  const data = error?.response?.data;
  if (!data) return fallback;
  if (typeof data === 'string') return data;
  if (data.detail) return data.detail;
  const first = Object.values(data)[0];
  return Array.isArray(first) ? first[0] : String(first || fallback);
}

function ShiftsPanel() {
  const [shifts, setShifts] = useState([]);
  const [loading, setLoading] = useState(false);
  const [message, setMessage] = useState({ type: '', text: '' });
  const [editing, setEditing] = useState(null); // null = closed, {} = new, shift = edit
  const [form, setForm] = useState(EMPTY_FORM);
  const [saving, setSaving] = useState(false);
  const [deleting, setDeleting] = useState(null);

  const loadShifts = async () => {
    setLoading(true);
    try {
      const { data } = await api.get('/organisations/shifts/');
      setShifts(Array.isArray(data) ? data : data.results || []);
    } catch (error) {
      setMessage({ type: 'error', text: 'Unable to load shifts.' });
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadShifts();
  }, []);

  const openEditor = (shift = {}) => {
    setEditing(shift);
    setForm({
      name: shift.name || '',
      start_time_ist: toTimeInput(shift.start_time_ist),
      end_time_ist: toTimeInput(shift.end_time_ist),
    });
  };

  const closeEditor = () => {
    setEditing(null);
    setForm(EMPTY_FORM);
  };

  const handleChange = (field) => (event) => setForm((prev) => ({ ...prev, [field]: event.target.value }));

  const handleSave = async () => {
    if (!form.name.trim() || !form.start_time_ist || !form.end_time_ist) {
      setMessage({ type: 'error', text: 'Shift name, start time and end time are required.' });
      return;
    }
    setSaving(true);
    try {
      if (editing?.id) {
        await api.patch(`/organisations/shifts/${editing.id}/`, form);
        setMessage({ type: 'success', text: 'Shift updated.' });
      } else {
        await api.post('/organisations/shifts/', form);
        setMessage({ type: 'success', text: 'Shift created.' });
      }
      closeEditor();
      await loadShifts();
    } catch (error) {
      setMessage({ type: 'error', text: errorText(error, 'Unable to save shift.') });
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async () => {
    try {
      await api.delete(`/organisations/shifts/${deleting.id}/`);
      setMessage({ type: 'success', text: 'Shift deleted.' });
      setDeleting(null);
      await loadShifts();
    } catch (error) {
      setMessage({ type: 'error', text: errorText(error, 'Unable to delete shift.') });
    }
  };

  const preview = describeShift(form.start_time_ist, form.end_time_ist);

  return (
    <Paper sx={{ p: 3, borderRadius: 2 }}>
      <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 1 }}>
        <Typography variant="subtitle1" fontWeight={700}>Shifts</Typography>
        <Button variant="contained" size="small" startIcon={<AddIcon />} onClick={() => openEditor()}>
          Add shift
        </Button>
      </Box>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
        Define shifts in IST; the US Eastern time is worked out automatically. Assign a shift to each
        employee from their Edit Employee form.
      </Typography>

      {message.text && (
        <Alert severity={message.type || 'info'} sx={{ mb: 2 }} onClose={() => setMessage({ type: '', text: '' })}>
          {message.text}
        </Alert>
      )}

      {loading ? (
        <Box sx={{ display: 'flex', justifyContent: 'center', py: 4 }}><CircularProgress size={28} /></Box>
      ) : shifts.length === 0 ? (
        <Typography variant="body2" color="text.secondary">No shifts yet.</Typography>
      ) : (
        <Grid container spacing={2}>
          {shifts.map((shift) => {
            const times = describeShift(shift.start_time_ist, shift.end_time_ist);
            return (
              <Grid size={{ xs: 12, sm: 6, md: 4 }} key={shift.id}>
                <Paper variant="outlined" sx={{ p: 2, borderRadius: 2, height: '100%' }}>
                  <Box sx={{ display: 'flex', alignItems: 'flex-start', gap: 1 }}>
                    <AccessTimeIcon fontSize="small" sx={{ mt: '2px', color: 'text.secondary' }} />
                    <Box sx={{ flex: 1, minWidth: 0 }}>
                      <Typography variant="subtitle2" fontWeight={700} noWrap>{shift.name}</Typography>
                      <Typography variant="body2">{times?.ist}</Typography>
                      <Typography variant="body2" color="text.secondary">{times?.eastern}</Typography>
                      <Chip
                        size="small"
                        sx={{ mt: 1 }}
                        label={`${shift.employee_count} employee${shift.employee_count === 1 ? '' : 's'}`}
                      />
                    </Box>
                    <Tooltip title="Edit shift">
                      <IconButton size="small" onClick={() => openEditor(shift)}><EditIcon fontSize="small" /></IconButton>
                    </Tooltip>
                    <Tooltip title="Delete shift">
                      <IconButton size="small" color="error" onClick={() => setDeleting(shift)}>
                        <DeleteIcon fontSize="small" />
                      </IconButton>
                    </Tooltip>
                  </Box>
                </Paper>
              </Grid>
            );
          })}
        </Grid>
      )}

      <Dialog open={Boolean(editing)} onClose={closeEditor} maxWidth="xs" fullWidth>
        <DialogTitle>{editing?.id ? 'Edit Shift' : 'New Shift'}</DialogTitle>
        <DialogContent sx={{ pt: '12px !important' }}>
          <TextField
            label="Shift name"
            value={form.name}
            onChange={handleChange('name')}
            fullWidth
            size="small"
            sx={{ mb: 2 }}
            autoFocus
          />
          <Grid container spacing={2}>
            <Grid size={6}>
              <TextField
                label="Start time (IST)"
                type="time"
                value={form.start_time_ist}
                onChange={handleChange('start_time_ist')}
                fullWidth
                size="small"
                InputLabelProps={{ shrink: true }}
              />
            </Grid>
            <Grid size={6}>
              <TextField
                label="End time (IST)"
                type="time"
                value={form.end_time_ist}
                onChange={handleChange('end_time_ist')}
                fullWidth
                size="small"
                InputLabelProps={{ shrink: true }}
              />
            </Grid>
          </Grid>
          <Box sx={{ mt: 2, p: 1.5, bgcolor: 'action.hover', borderRadius: 1 }}>
            <Typography variant="caption" color="text.secondary" display="block">US Eastern</Typography>
            <Typography variant="body2" fontWeight={600}>{preview ? preview.eastern : '—'}</Typography>
          </Box>
        </DialogContent>
        <DialogActions>
          <Button onClick={closeEditor} disabled={saving}>Cancel</Button>
          <Button variant="contained" onClick={handleSave} disabled={saving}>
            {editing?.id ? 'Save' : 'Create'}
          </Button>
        </DialogActions>
      </Dialog>

      <Dialog open={Boolean(deleting)} onClose={() => setDeleting(null)} maxWidth="xs" fullWidth>
        <DialogTitle>Delete shift?</DialogTitle>
        <DialogContent>
          <Typography variant="body2">
            Delete <strong>{deleting?.name}</strong>?
            {deleting?.employee_count
              ? ` ${deleting.employee_count} employee${deleting.employee_count === 1 ? '' : 's'} will be left without a shift.`
              : ''}
          </Typography>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setDeleting(null)}>Cancel</Button>
          <Button color="error" variant="contained" onClick={handleDelete}>Delete</Button>
        </DialogActions>
      </Dialog>
    </Paper>
  );
}

export default ShiftsPanel;
