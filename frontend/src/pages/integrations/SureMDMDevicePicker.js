import React, { useEffect, useMemo, useState } from 'react';
import { Box, Chip, MenuItem, Stack, TextField, Tooltip, Typography } from '@mui/material';
import { DataGrid } from '@mui/x-data-grid';

const EMPTY_SELECTION = { type: 'include', ids: new Set() };

export const STATUS_COLORS = {
  DEPLOYED: 'success',
  PENDING: 'warning',
  SCHEDULED: 'info',
  NOT_QUEUED: 'default',
  UNKNOWN: 'default',
};

export const STATUS_LABELS = {
  DEPLOYED: 'Deployed',
  PENDING: 'Pending',
  SCHEDULED: 'Scheduled',
  NOT_QUEUED: 'Not queued',
  UNKNOWN: 'Unknown',
};

const gridSx = {
  border: 'none',
  minWidth: 500,
  fontSize: 13.5,
  '& .MuiDataGrid-columnHeaders': { backgroundColor: '#F8FAFC', borderBottom: '1px solid #E2E8F0' },
  '& .MuiDataGrid-columnHeaderTitle': { fontWeight: 700, fontSize: 12, color: '#64748B', textTransform: 'uppercase', letterSpacing: '0.05em' },
  '& .MuiDataGrid-cell': { borderBottom: '1px solid #F1F5F9', '&:focus': { outline: 'none' }, '&:focus-within': { outline: 'none' } },
  '& .MuiDataGrid-footerContainer': { borderTop: '1px solid #E2E8F0', backgroundColor: '#F8FAFC' },
};

function selectedIdsFrom(model, rows) {
  // DataGrid can report "everything except these" after a header select-all.
  if (model.type === 'exclude') {
    return rows.map((row) => row.id).filter((id) => !model.ids.has(id));
  }
  return Array.from(model.ids);
}

/**
 * SureMDM device table with category filter, search and checkbox selection.
 * Reports the selected device ids through onSelectedIdsChange; shows a
 * per-device job status column from statusByDevice ({ [suremdmDeviceId]: entry }).
 */
function SureMDMDevicePicker({ devices, statusByDevice = {}, statusHeader = 'Deployment', onSelectedIdsChange }) {
  const [category, setCategory] = useState('all');
  const [search, setSearch] = useState('');
  const [selection, setSelection] = useState(EMPTY_SELECTION);

  const categories = useMemo(
    () => Array.from(new Set(devices.map((device) => device.category).filter(Boolean))).sort(),
    [devices]
  );

  const filteredDevices = useMemo(() => {
    const query = search.trim().toLowerCase();
    return devices.filter((device) => {
      if (category !== 'all' && device.category !== category) return false;
      if (!query) return true;
      return [device.name, device.serial_number, device.system_tag, device.model]
        .filter(Boolean)
        .some((value) => String(value).toLowerCase().includes(query));
    });
  }, [devices, category, search]);

  const selectedIds = useMemo(
    () => selectedIdsFrom(selection, filteredDevices),
    [selection, filteredDevices]
  );

  useEffect(() => {
    onSelectedIdsChange(selectedIds);
  }, [selectedIds, onSelectedIdsChange]);

  const columns = [
    { field: 'name', headerName: 'Device', flex: 1, minWidth: 180 },
    { field: 'category', headerName: 'Category', width: 150 },
    { field: 'platform', headerName: 'Platform', width: 130 },
    { field: 'serial_number', headerName: 'Serial', width: 150 },
    {
      field: 'deploy_status',
      headerName: statusHeader,
      width: 150,
      sortable: false,
      renderCell: ({ row }) => {
        const entry = statusByDevice[row.suremdm_device_id];
        if (!entry) return <Typography variant="body2" color="text.secondary">—</Typography>;
        const label = STATUS_LABELS[entry.status] || entry.status;
        return (
          <Tooltip title={entry.error || entry.comments || ''}>
            <Chip size="small" label={label} color={STATUS_COLORS[entry.status] || 'default'} />
          </Tooltip>
        );
      },
    },
  ];

  return (
    <>
      <Stack direction={{ xs: 'column', md: 'row' }} spacing={2} sx={{ mb: 2 }}>
        <TextField
          select
          label="Category"
          size="small"
          value={category}
          onChange={(e) => setCategory(e.target.value)}
          sx={{ minWidth: 200 }}
        >
          <MenuItem value="all">All categories</MenuItem>
          {categories.map((name) => (
            <MenuItem key={name} value={name}>{name}</MenuItem>
          ))}
        </TextField>
        <TextField
          label="Search devices"
          size="small"
          fullWidth
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
      </Stack>

      <Box sx={{ overflowX: 'auto', WebkitOverflowScrolling: 'touch' }}>
        <DataGrid
          rows={filteredDevices}
          columns={columns}
          autoHeight
          checkboxSelection
          disableRowSelectionOnClick
          rowSelectionModel={selection}
          onRowSelectionModelChange={setSelection}
          pageSizeOptions={[10, 25, 50]}
          initialState={{ pagination: { paginationModel: { pageSize: 10 } } }}
          sx={gridSx}
        />
      </Box>
    </>
  );
}

export default SureMDMDevicePicker;
