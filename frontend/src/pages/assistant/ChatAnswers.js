import React, { useCallback, useEffect, useState } from 'react';
import {
  Alert,
  Autocomplete,
  Box,
  Button,
  Chip,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControlLabel,
  IconButton,
  MenuItem,
  Paper,
  Snackbar,
  Stack,
  Switch,
  TextField,
  Tooltip,
  Typography,
  useMediaQuery,
  useTheme,
} from '@mui/material';
import DeleteIcon from '@mui/icons-material/Delete';
import EditIcon from '@mui/icons-material/Edit';
import DataTable from '../../components/common/DataTable';
import ConfirmDialog from '../../components/common/ConfirmDialog';
import api from '../../api/axios';

const URL = '/assistant/answers/';

const AUDIENCES = [
  { value: 'all', label: 'IT, HR and super admins' },
  { value: 'it', label: 'IT and super admins' },
  { value: 'hr', label: 'HR and super admins' },
  { value: 'admin', label: 'Super admins only' },
];

const ROLES = [
  { value: 'super_admin', label: 'Super admin' },
  { value: 'it_specialist', label: 'IT specialist' },
  { value: 'hr', label: 'HR' },
];

const EMPTY_FORM = {
  question: '',
  alternatives: '',
  answer_type: 'text',
  answer_text: '',
  lookup_question: '',
  link_path: '',
  link_label: '',
  audience: 'all',
  is_suggested: false,
  is_active: true,
};

const toLines = (text) => text.split('\n').map((line) => line.trim()).filter(Boolean);

/** Field errors as { field: message }, from a DRF 400 response. */
const fieldErrors = (error) => {
  const data = error.response?.data;
  if (error.response?.status !== 400 || !data || typeof data !== 'object') return {};
  const first = (value) => {
    if (typeof value === 'string') return value;
    const inner = value && typeof value === 'object' ? Object.values(value)[0] : null;
    return inner ? first(inner) : 'Check this field.';
  };
  return Object.fromEntries(Object.entries(data).map(([field, value]) => [field, first(value)]));
};

const sourceOf = (result) => {
  if (result.intent === 'saved') return { label: 'Your saved answer', color: 'success' };
  if (['unknown', 'not_found', 'empty'].includes(result.intent)) return { label: 'No answer', color: 'warning' };
  return { label: 'Built-in answer', color: 'info' };
};

function TryQuestion() {
  const [question, setQuestion] = useState('');
  const [role, setRole] = useState('super_admin');
  const [result, setResult] = useState(null);
  const [error, setError] = useState('');

  const run = async (event) => {
    event.preventDefault();
    setError('');
    try {
      const { data } = await api.post(`${URL}try/`, { question, role });
      setResult(data);
    } catch {
      setResult(null);
      setError('Could not get an answer. Try again.');
    }
  };

  return (
    <Paper variant="outlined" sx={{ p: 2, mb: 3 }}>
      <Typography variant="subtitle1" sx={{ fontWeight: 600 }}>Try a question</Typography>
      <Typography variant="body2" sx={{ color: 'text.secondary', mb: 1.5 }}>
        See what the chat would answer before your team asks.
      </Typography>
      <Stack component="form" onSubmit={run} direction={{ xs: 'column', sm: 'row' }} spacing={1.5}>
        <TextField
          size="small"
          fullWidth
          label="Question"
          value={question}
          onChange={(event) => setQuestion(event.target.value)}
          slotProps={{ htmlInput: { maxLength: 500 } }}
        />
        <TextField
          select
          size="small"
          label="Asked by"
          value={role}
          onChange={(event) => setRole(event.target.value)}
          sx={{ minWidth: 150 }}
        >
          {ROLES.map((item) => <MenuItem key={item.value} value={item.value}>{item.label}</MenuItem>)}
        </TextField>
        <Button type="submit" variant="outlined" disabled={!question.trim()}>Try</Button>
      </Stack>
      {error && <Alert severity="error" sx={{ mt: 1.5 }}>{error}</Alert>}
      {result && (
        <Box sx={{ mt: 1.5 }}>
          <Chip size="small" {...sourceOf(result)} sx={{ mb: 1 }} />
          <Typography variant="body2" sx={{ whiteSpace: 'pre-wrap' }}>{result.text}</Typography>
          {(result.items || []).map((item, index) => (
            <Typography key={`${item.label}-${index}`} variant="body2" sx={{ color: 'text.secondary' }}>
              • {item.label}{item.detail ? ` — ${item.detail}` : ''}
            </Typography>
          ))}
        </Box>
      )}
    </Paper>
  );
}

function ChatAnswers() {
  const theme = useTheme();
  const fullScreen = useMediaQuery(theme.breakpoints.down('sm'));
  const [rows, setRows] = useState([]);
  const [lookups, setLookups] = useState([]);
  const [loading, setLoading] = useState(false);
  const [editing, setEditing] = useState(null); // null = closed, {} = new, row = edit
  const [form, setForm] = useState(EMPTY_FORM);
  const [errors, setErrors] = useState({});
  const [saving, setSaving] = useState(false);
  const [deleting, setDeleting] = useState(null);
  const [snack, setSnack] = useState({ open: false, msg: '', severity: 'success' });

  const showSnack = (msg, severity = 'success') => setSnack({ open: true, msg, severity });

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const { data } = await api.get(URL);
      setRows(data);
    } catch {
      showSnack('Failed to load the saved questions.', 'error');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
    api.get(`${URL}lookups/`).then(({ data }) => setLookups(data.lookups)).catch(() => setLookups([]));
  }, [load]);

  const openForm = (row) => {
    setErrors({});
    setForm(row ? { ...row, alternatives: row.alternatives.join('\n') } : EMPTY_FORM);
    setEditing(row || {});
  };

  const field = (name) => ({
    value: form[name],
    onChange: (event) => setForm((current) => ({ ...current, [name]: event.target.value })),
    error: Boolean(errors[name]),
    fullWidth: true,
    margin: 'normal',
  });

  const toggle = (name) => ({
    checked: form[name],
    onChange: (event) => setForm((current) => ({ ...current, [name]: event.target.checked })),
  });

  const save = async () => {
    setSaving(true);
    setErrors({});
    const body = { ...form, alternatives: toLines(form.alternatives) };
    try {
      if (editing.id) await api.patch(`${URL}${editing.id}/`, body);
      else await api.post(URL, body);
      showSnack(editing.id ? 'Question updated.' : 'Question added. The chat can answer it now.');
      setEditing(null);
      load();
    } catch (error) {
      const found = fieldErrors(error);
      setErrors(found);
      if (!Object.keys(found).length) showSnack('Save failed. Try again.', 'error');
    } finally {
      setSaving(false);
    }
  };

  const setActive = async (row, isActive) => {
    try {
      await api.patch(`${URL}${row.id}/`, { is_active: isActive });
      setRows((current) => current.map((item) => (item.id === row.id ? { ...item, is_active: isActive } : item)));
    } catch {
      showSnack('Could not change the question.', 'error');
    }
  };

  const remove = async () => {
    try {
      await api.delete(`${URL}${deleting.id}/`);
      showSnack('Question deleted.');
      load();
    } catch {
      showSnack('Delete failed.', 'error');
    } finally {
      setDeleting(null);
    }
  };

  const columns = [
    { field: 'question', headerName: 'Question', flex: 1.4, minWidth: 220 },
    {
      field: 'answer_text',
      headerName: 'Answer',
      flex: 1.6,
      minWidth: 220,
      valueGetter: (value, row) => (row.answer_type === 'lookup' ? `Live data: ${row.lookup_question}` : value),
    },
    {
      field: 'audience',
      headerName: 'Who can see it',
      width: 190,
      valueGetter: (value) => AUDIENCES.find((item) => item.value === value)?.label || value,
    },
    {
      field: 'is_active',
      headerName: 'On',
      width: 80,
      renderCell: ({ row }) => (
        <Switch
          size="small"
          checked={row.is_active}
          onChange={(event) => setActive(row, event.target.checked)}
          slotProps={{ input: { 'aria-label': `Use "${row.question}" in the chat` } }}
        />
      ),
    },
    {
      field: 'actions',
      headerName: 'Actions',
      width: 110,
      sortable: false,
      renderCell: ({ row }) => (
        <Box>
          <Tooltip title="Edit">
            <IconButton size="small" onClick={() => openForm(row)}><EditIcon fontSize="small" /></IconButton>
          </Tooltip>
          <Tooltip title="Delete">
            <IconButton size="small" color="error" onClick={() => setDeleting(row)}><DeleteIcon fontSize="small" /></IconButton>
          </Tooltip>
        </Box>
      ),
    },
  ];

  const live = form.answer_type === 'lookup';

  return (
    <Box>
      <TryQuestion />
      <DataTable
        title="Chat Answers"
        rows={rows}
        columns={columns}
        loading={loading}
        onRefresh={load}
        onAdd={() => openForm(null)}
        addLabel="Add Question"
        searchable
      />

      <Dialog open={Boolean(editing)} onClose={() => setEditing(null)} maxWidth="sm" fullWidth fullScreen={fullScreen}>
        <DialogTitle>{editing?.id ? 'Edit Question' : 'Add Question'}</DialogTitle>
        <DialogContent>
          <TextField
            {...field('question')}
            label="Question"
            required
            helperText={errors.question || 'For example: How do I connect to the VPN?'}
            slotProps={{ htmlInput: { maxLength: 200 } }}
          />
          <TextField
            {...field('alternatives')}
            label="Other ways to ask it"
            multiline
            minRows={2}
            helperText={errors.alternatives || 'Optional. One per line, up to 20. Small wording changes are matched already.'}
          />
          <TextField {...field('answer_type')} select label="Answer with" helperText={errors.answer_type}>
            <MenuItem value="text">Fixed text I write</MenuItem>
            <MenuItem value="lookup">Live portal data</MenuItem>
          </TextField>
          {live && (
            <Autocomplete
              freeSolo
              options={lookups}
              value={form.lookup_question || null}
              inputValue={form.lookup_question}
              onInputChange={(event, value) => {
                // Without an event this is the field resetting itself on opening, which would clear the saved value.
                if (event) setForm((current) => ({ ...current, lookup_question: value }));
              }}
              renderInput={(params) => (
                <TextField
                  {...params}
                  label="Use the live answer to"
                  required
                  margin="normal"
                  error={Boolean(errors.lookup_question)}
                  helperText={errors.lookup_question || 'Pick a built-in question, or type one like it.'}
                />
              )}
            />
          )}
          <TextField
            {...field('answer_text')}
            label={live ? 'Text above the live data' : 'Answer'}
            required={!live}
            multiline
            minRows={live ? 1 : 4}
            helperText={errors.answer_text || (live ? 'Optional.' : 'Don\'t put passwords here: everyone selected below can read it.')}
            slotProps={{ htmlInput: { maxLength: 2000 } }}
          />
          <Stack direction={{ xs: 'column', sm: 'row' }} spacing={{ sm: 2 }}>
            <TextField
              {...field('link_path')}
              label="Portal page to link"
              helperText={errors.link_path || 'Optional, such as /tickets'}
              slotProps={{ htmlInput: { maxLength: 200 } }}
            />
            <TextField
              {...field('link_label')}
              label="Link text"
              helperText={errors.link_label || 'Optional, such as Open Tickets'}
              slotProps={{ htmlInput: { maxLength: 80 } }}
            />
          </Stack>
          <TextField {...field('audience')} select label="Who can see it" helperText={errors.audience}>
            {AUDIENCES.map((item) => <MenuItem key={item.value} value={item.value}>{item.label}</MenuItem>)}
          </TextField>
          <Stack sx={{ mt: 1 }}>
            <FormControlLabel control={<Switch {...toggle('is_suggested')} />} label="Show as a suggestion when the chat opens" />
            <FormControlLabel control={<Switch {...toggle('is_active')} />} label="Use in the chat" />
          </Stack>
        </DialogContent>
        <DialogActions sx={{ px: 3, pb: 2 }}>
          <Button onClick={() => setEditing(null)}>Cancel</Button>
          <Button variant="contained" onClick={save} disabled={saving || !form.question.trim()}>
            {saving ? 'Saving...' : 'Save'}
          </Button>
        </DialogActions>
      </Dialog>

      <ConfirmDialog
        open={Boolean(deleting)}
        title="Delete Question"
        message={`Delete "${deleting?.question}"? The chat will stop answering it. To pause it instead, switch it off.`}
        onConfirm={remove}
        onCancel={() => setDeleting(null)}
        confirmLabel="Delete"
      />

      <Snackbar open={snack.open} autoHideDuration={4000} onClose={() => setSnack({ ...snack, open: false })}>
        <Alert severity={snack.severity} onClose={() => setSnack({ ...snack, open: false })}>{snack.msg}</Alert>
      </Snackbar>
    </Box>
  );
}

export default ChatAnswers;
