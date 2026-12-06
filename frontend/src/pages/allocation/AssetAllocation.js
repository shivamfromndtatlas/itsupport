import React, { useState, useEffect, useCallback, useMemo, useRef } from 'react';
import {
  Box,
  Tabs,
  Tab,
  Paper,
  Typography,
  Dialog,
  DialogTitle,
  DialogContent,
  DialogActions,
  TextField,
  Button,
  MenuItem,
  Chip,
  IconButton,
  Tooltip,
  Snackbar,
  Alert,
  Grid,
  useMediaQuery,
  useTheme,
} from '@mui/material';
import SettingsBackupRestoreIcon from '@mui/icons-material/SettingsBackupRestore';
import DeleteIcon from '@mui/icons-material/Delete';
import EditIcon from '@mui/icons-material/Edit';
import PrintIcon from '@mui/icons-material/Print';
import { QRCodeSVG } from 'qrcode.react';
import DataTable from '../../components/common/DataTable';
import ConfirmDialog from '../../components/common/ConfirmDialog';
import EmployeeLink from '../../components/common/EmployeeLink';
import api from '../../api/axios';

function TabPanel({ value, index, children }) {
  return value === index ? <Box sx={{ pt: 2 }}>{children}</Box> : null;
}

function extractErrorMessage(err, fallback) {
  const data = err.response?.data;
  if (!data) return fallback;
  if (data.detail) return data.detail;
  const firstFieldError = Object.values(data).find((value) => value);
  if (Array.isArray(firstFieldError)) return firstFieldError[0];
  if (typeof firstFieldError === 'string') return firstFieldError;
  return fallback;
}

const EMPTY_HW_FORM = {
  employee: '',
  asset: '',
  assigned_date: new Date().toISOString().split('T')[0],
  notes: '',
};

const EMPTY_SW_FORM = {
  target: 'employee', // 'employee' | 'asset'
  employee: '',
  assets: [],
  license: '',
  assigned_date: '',
  notes: '',
};

const EMPTY_SW_EDIT_FORM = {
  id: null,
  target: 'employee',
  employee: '',
  asset_label: '',
  assigned_date: '',
  notes: '',
};

function AssetAllocation() {
  const theme = useTheme();
  const fullScreen = useMediaQuery(theme.breakpoints.down('sm'));
  const [tab, setTab] = useState(0);

  // Hardware
  const [hwAllocations, setHwAllocations] = useState([]);
  const [hwLoading, setHwLoading] = useState(false);
  const [hwDialog, setHwDialog] = useState(false);
  const [hwForm, setHwForm] = useState(EMPTY_HW_FORM);
  const [savingHw, setSavingHw] = useState(false);
  const [recoverHw, setRecoverHw] = useState({ open: false, row: null });
  const [deleteHw, setDeleteHw] = useState({ open: false, row: null });
  const [qrDialog, setQrDialog] = useState({ open: false, data: null, asset: null });

  // Software
  const [swAllocations, setSwAllocations] = useState([]);
  const [swLoading, setSwLoading] = useState(false);
  const [swDialog, setSwDialog] = useState(false);
  const [swForm, setSwForm] = useState(EMPTY_SW_FORM);
  const [savingSw, setSavingSw] = useState(false);
  const [revokeSw, setRevokeSw] = useState({ open: false, row: null });
  const [swEditDialog, setSwEditDialog] = useState(false);
  const [swEditForm, setSwEditForm] = useState(EMPTY_SW_EDIT_FORM);
  const [savingSwEdit, setSavingSwEdit] = useState(false);

  // Dropdowns
  const [employees, setEmployees] = useState([]);
  const [availableAssets, setAvailableAssets] = useState([]);
  const [allAssets, setAllAssets] = useState([]);
  const [availableLicenses, setAvailableLicenses] = useState([]);
  const [assetTypes, setAssetTypes] = useState([]);
  const [assetTypeFilter, setAssetTypeFilter] = useState([]);
  const [selectedCategory, setSelectedCategory] = useState('');

  const assetTypeOptions = useMemo(() => {
    const filterKey = tab === 0 ? 'hardware' : 'software';
    return assetTypes.filter((type) => type.asset_type === filterKey);
  }, [assetTypes, tab]);

  // Every hardware asset (laptops/devices) - target list for device-linked licences.
  const hardwareAssets = useMemo(() => {
    const hardwareTypeIds = new Set(
      assetTypes.filter((t) => t.asset_type === 'hardware').map((t) => String(t.id))
    );
    const hardwareTypeNames = new Set(
      assetTypes.filter((t) => t.asset_type === 'hardware').map((t) => t.name)
    );
    return allAssets
      .filter((a) => {
        const typeId = String(a.asset_type?.id ?? a.asset_type ?? '');
        const typeName = a.asset_type_name || a.asset_type?.name || '';
        // If we can't resolve asset types yet, show everything rather than nothing.
        if (!hardwareTypeIds.size && !hardwareTypeNames.size) return true;
        return hardwareTypeIds.has(typeId) || hardwareTypeNames.has(typeName);
      })
      .sort((a, b) => String(a.asset_id).localeCompare(String(b.asset_id)));
  }, [allAssets, assetTypes]);

  const allocatedAssetIds = useMemo(() => {
    return new Set(
      hwAllocations
        .filter((row) => String(row.status || '').toLowerCase() === 'active')
        .map((row) => String(row.asset_detail?.id || row.asset || row.asset_id || ''))
        .filter(Boolean)
    );
  }, [hwAllocations]);

  const filteredAvailableAssets = useMemo(() => {
    if (!selectedCategory) return [];
    return availableAssets.filter((asset) => {
      const status = String(asset.status || '').toLowerCase();
      const assetTypeId = asset.asset_type?.id ?? asset.asset_type;
      const assetTypeName = asset.asset_type_name || asset.asset_type?.name || '';
      return (
        status === 'available' &&
        (String(assetTypeId) === String(selectedCategory) || String(assetTypeName) === String(selectedCategory)) &&
        !allocatedAssetIds.has(String(asset.id))
      );
    });
  }, [availableAssets, selectedCategory, allocatedAssetIds]);

  const [snack, setSnack] = useState({ open: false, msg: '', severity: 'success' });
  const qrRef = useRef();

  const showSnack = (msg, severity = 'success') => setSnack({ open: true, msg, severity });

  const formatAssetLabel = (asset) => {
    if (!asset) return '';
    const values = asset.attribute_values_with_names || asset.attribute_values || {};
    const make = values.make || values.Make || values.make_name || values.MakeName || values.Brand || values.brand || '';
    const model = values.model || values.Model || values.model_name || values.ModelName || '';
    const typeName = asset.asset_type_name || asset.asset_type || '';
    const details = [make, model].filter(Boolean).join(' - ');
    if (details && typeName) {
      return `${asset.asset_id} (${details} • ${typeName})`;
    }
    if (details) return `${asset.asset_id} (${details})`;
    if (typeName) return `${asset.asset_id} (${typeName})`;
    return asset.asset_id;
  };

  const fetchAll = useCallback(async () => {
    setHwLoading(true);
    setSwLoading(true);
    try {
      const [hwRes, swRes, empRes, assetRes, allAssetRes, licRes, typeRes] = await Promise.all([
        api.get('/allocation/assets/').catch(() => ({ data: [] })),
        api.get('/allocation/licenses/').catch(() => ({ data: [] })),
        api.get('/employees/?scope=allocatable').catch(() => ({ data: [] })),
        api.get('/inventory/assets/?status=available&source=portal').catch(() => ({ data: [] })),
        api.get('/inventory/assets/?source=portal').catch(() => ({ data: [] })),
        api.get('/inventory/software-licenses/').catch(() => ({ data: [] })),
        api.get('/inventory/asset-types/').catch(() => ({ data: [] })),
      ]);

      const hw = Array.isArray(hwRes.data) ? hwRes.data : hwRes.data.results || [];
      const sw = Array.isArray(swRes.data) ? swRes.data : swRes.data.results || [];
      const emp = Array.isArray(empRes.data) ? empRes.data : empRes.data.results || [];
      const assets = Array.isArray(assetRes.data) ? assetRes.data : assetRes.data.results || [];
      const everyAsset = Array.isArray(allAssetRes.data) ? allAssetRes.data : allAssetRes.data.results || [];
      const lics = Array.isArray(licRes.data) ? licRes.data : licRes.data.results || [];

      setHwAllocations(hw.map((r) => ({ ...r, id: r.id || r.pk })));
      setSwAllocations(sw.map((r) => ({ ...r, id: r.id || r.pk })));
      setEmployees(emp.map((e) => ({ ...e, id: e.id || e.pk })));
      setAvailableAssets(
        assets
          .map((a) => ({ ...a, id: a.id || a.pk }))
          .filter((a) => String(a.status || '').toLowerCase() === 'available')
      );
      setAllAssets(everyAsset.map((a) => ({ ...a, id: a.id || a.pk })));
      setAvailableLicenses(lics.map((l) => ({ ...l, id: l.id || l.pk })));
      const types = Array.isArray(typeRes.data) ? typeRes.data : typeRes.data.results || [];
      setAssetTypes(types.map((t) => ({ ...t, id: t.id || t.pk })));
    } catch {
      showSnack('Failed to load data.', 'error');
    } finally {
      setHwLoading(false);
      setSwLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchAll();
  }, [fetchAll]);

  const handleAssignHw = async () => {
    setSavingHw(true);
    try {
      const res = await api.post('/allocation/assets/', hwForm);
      showSnack('Asset assigned successfully.');
      setHwDialog(false);
      setHwForm(EMPTY_HW_FORM);
      // Show QR
      const asset = availableAssets.find((a) => a.id === hwForm.asset || String(a.id) === String(hwForm.asset));
      const emp = employees.find((e) => e.id === hwForm.employee || String(e.id) === String(hwForm.employee));
      const qrData = JSON.stringify({
        allocation_id: res.data?.id,
        asset_id: asset?.asset_id || hwForm.asset,
        asset_type: asset?.asset_type,
        employee: emp?.full_name || emp?.email,
        assigned_date: hwForm.assigned_date,
      });
      setQrDialog({ open: true, data: qrData, asset: asset?.asset_id || hwForm.asset });
      fetchAll();
    } catch (err) {
      showSnack(extractErrorMessage(err, 'Assignment failed.'), 'error');
    } finally {
      setSavingHw(false);
    }
  };

  const handleRecoverHw = async () => {
    try {
      await api.post(`/allocation/assets/${recoverHw.row.id}/recover/`);
      showSnack('Asset recovered.');
      fetchAll();
    } catch {
      showSnack('Recovery failed.', 'error');
    } finally {
      setRecoverHw({ open: false, row: null });
    }
  };

  const handleDeleteHw = async () => {
    try {
      await api.delete(`/allocation/assets/${deleteHw.row.id}/`);
      showSnack('Asset allocation deleted.');
      fetchAll();
    } catch {
      showSnack('Delete failed.', 'error');
    } finally {
      setDeleteHw({ open: false, row: null });
    }
  };

  const handleAssignSw = async () => {
    if (!swForm.license) {
      showSnack('Please select a software license.', 'error');
      return;
    }
    if (!swForm.assigned_date) {
      showSnack('Please select an assignment date.', 'error');
      return;
    }
    if (swForm.target === 'employee' && !swForm.employee) {
      showSnack('Please select an employee.', 'error');
      return;
    }
    if (swForm.target === 'asset' && !swForm.assets.length) {
      showSnack('Please select at least one laptop / device.', 'error');
      return;
    }
    setSavingSw(true);
    try {
      if (swForm.target === 'asset') {
        const res = await api.post('/allocation/licenses/assign-devices/', {
          license: swForm.license,
          asset_ids: swForm.assets,
          assigned_date: swForm.assigned_date,
          notes: swForm.notes,
        });
        showSnack(res.data?.detail || 'License assigned to devices.');
      } else {
        await api.post('/allocation/licenses/', {
          license: swForm.license,
          employee: swForm.employee,
          assigned_date: swForm.assigned_date,
          notes: swForm.notes,
        });
        showSnack('License assigned successfully.');
      }
      setSwDialog(false);
      setSwForm(EMPTY_SW_FORM);
      fetchAll();
    } catch (err) {
      showSnack(extractErrorMessage(err, 'Assignment failed.'), 'error');
    } finally {
      setSavingSw(false);
    }
  };

  const openEditSw = (row) => {
    const isAsset = Boolean(row.asset_detail?.id || row.asset);
    setSwEditForm({
      id: row.id,
      target: isAsset ? 'asset' : 'employee',
      employee: row.employee_detail?.id || row.employee || '',
      asset_label: isAsset
        ? row.asset_detail?.asset_id || row.asset_id || String(row.asset)
        : '',
      assigned_date: row.assigned_date || '',
      notes: row.notes || '',
    });
    setSwEditDialog(true);
  };

  const handleUpdateSw = async () => {
    if (!swEditForm.assigned_date) {
      showSnack('Please select an assignment date.', 'error');
      return;
    }
    if (swEditForm.target === 'employee' && !swEditForm.employee) {
      showSnack('Please select an employee.', 'error');
      return;
    }
    setSavingSwEdit(true);
    try {
      const payload = {
        assigned_date: swEditForm.assigned_date,
        notes: swEditForm.notes,
      };
      if (swEditForm.target === 'employee') {
        payload.employee = swEditForm.employee;
      }
      await api.patch(`/allocation/licenses/${swEditForm.id}/`, payload);
      showSnack('License allocation updated.');
      setSwEditDialog(false);
      setSwEditForm(EMPTY_SW_EDIT_FORM);
      fetchAll();
    } catch (err) {
      showSnack(extractErrorMessage(err, 'Update failed.'), 'error');
    } finally {
      setSavingSwEdit(false);
    }
  };

  const handleRevokeSw = async () => {
    try {
      await api.post(`/allocation/licenses/${revokeSw.row.id}/revoke/`);
      showSnack('License revoked.');
      fetchAll();
    } catch {
      showSnack('Revoke failed.', 'error');
    } finally {
      setRevokeSw({ open: false, row: null });
    }
  };

  const handlePrintQR = () => {
    const svgEl = qrRef.current?.querySelector('svg');
    if (!svgEl) return;
    const printWindow = window.open('', '_blank');
    if (!printWindow) return;
    const svgContent = svgEl.outerHTML;
    const escapeHtml = (value) => String(value ?? '').replace(/[&<>"']/g, (ch) => (
      { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]
    ));
    const scriptClose = String.fromCharCode(60) + '/script>';
    const scriptTag = '<script>window.onload=()=>{window.print();window.close();}' + scriptClose;
    printWindow.document.write(
      '<html><head><title>Asset QR Label</title>' +
      '<style>body{font-family:sans-serif;text-align:center;padding:20px;}h2{margin-bottom:8px;}</style>' +
      '</head><body>' +
      '<h2>Asset: ' + escapeHtml(qrDialog.asset) + '</h2>' +
      svgContent +
      scriptTag +
      '</body></html>'
    );
    printWindow.document.close();
  };

  const findAttributeValue = (attributes, searchTerms) => {
    if (!attributes) return '--';
    for (const term of searchTerms) {
      if (attributes[term]) return attributes[term];
    }
    return '--';
  };

  const hwColumns = [
    {
      field: 'asset_detail',
      headerName: 'Asset IDs',
      flex: 0.8,
      renderCell: ({ row }) => row.asset_detail?.asset_id || row.asset_id || row.asset || '--',
    },
    {
      field: 'asset_type',
      headerName: 'Asset Type',
      flex: 0.8,
      renderCell: ({ row }) => row.asset_detail?.asset_type_name || row.asset_detail?.asset_type || '--',
    },
    {
      field: 'brand_name',
      headerName: 'Brand Name',
      flex: 0.8,
      renderCell: ({ row }) => {
        const values = row.asset_detail?.attribute_values_with_names || row.asset_detail?.attribute_values || {};
        return findAttributeValue(values, ['Brand', 'brand', 'Make', 'make', 'Manufacturer', 'manufacturer']);
      },
    },
    {
      field: 'model',
      headerName: 'Model',
      flex: 0.8,
      renderCell: ({ row }) => {
        const values = row.asset_detail?.attribute_values_with_names || row.asset_detail?.attribute_values || {};
        return findAttributeValue(values, ['Model', 'model']);
      },
    },
    {
      field: 'employee_detail',
      headerName: 'Employee Name',
      flex: 1,
      renderCell: ({ row }) => {
        const employeeId = row.employee_detail?.id || row.employee || row.employee_detail?.employee?.id;
        const label = row.employee_detail?.full_name || row.employee_name || row.employee || '--';
        return <EmployeeLink employeeId={employeeId}>{label}</EmployeeLink>;
      },
    },
    { field: 'assigned_date', headerName: 'Assigned Date', width: 140 },
    {
      field: 'status',
      headerName: 'Asset Condition',
      width: 140,
      renderCell: ({ row }) => {
        const attrValues = row.asset_detail?.attribute_values_with_names || row.asset_detail?.attribute_values || {};
        const condition = attrValues.condition || attrValues.Condition || 'Active';
        const colorMap = {
          'Good': 'success',
          'Fair': 'warning',
          'Poor': 'error',
          'Active': 'primary',
          'Recovered': 'default',
        };
        return (
          <Chip
            label={condition}
            color={colorMap[condition] || 'default'}
            size="small"
            sx={{ textTransform: 'capitalize' }}
          />
        );
      },
    },
    {
      field: 'actions',
      headerName: 'Actions',
      width: 140,
      sortable: false,
      renderCell: ({ row }) => (
        <Box>
          {row.status !== 'recovered' && (
            <Tooltip title="Recover Asset">
              <IconButton
                size="small"
                color="warning"
                onClick={() => setRecoverHw({ open: true, row })}
              >
                <SettingsBackupRestoreIcon fontSize="small" />
              </IconButton>
            </Tooltip>
          )}
          <Tooltip title="Delete Allocation">
            <IconButton
              size="small"
              color="error"
              onClick={() => setDeleteHw({ open: true, row })}
            >
              <DeleteIcon fontSize="small" />
            </IconButton>
          </Tooltip>
        </Box>
      ),
    },
  ];

  const swColumns = [
    {
      field: 'license_detail',
      headerName: 'Software',
      flex: 1,
      renderCell: ({ row }) =>
        row.license_detail?.software_name || row.software_name || row.software_license || '--',
    },
    {
      field: 'employee_detail',
      headerName: 'Assigned To',
      flex: 1,
      renderCell: ({ row }) => {
        const assetId = row.asset_detail?.asset_id || (row.asset ? row.asset_id : '');
        if (assetId) {
          return <Chip label={assetId} size="small" variant="outlined" color="info" />;
        }
        const employeeId = row.employee_detail?.id || row.employee || row.employee_detail?.employee?.id;
        const label = row.employee_detail?.full_name || row.employee_name || row.employee || '--';
        return <EmployeeLink employeeId={employeeId}>{label}</EmployeeLink>;
      },
    },
    {
      field: 'target_type',
      headerName: 'Type',
      width: 110,
      renderCell: ({ row }) => {
        const isAsset = Boolean(row.asset_detail?.id || row.asset);
        return (
          <Chip
            label={isAsset ? 'Device' : 'Employee'}
            size="small"
            color={isAsset ? 'info' : 'default'}
            variant={isAsset ? 'filled' : 'outlined'}
          />
        );
      },
    },
    { field: 'assigned_date', headerName: 'Assigned Date', width: 140 },
    {
      field: 'status',
      headerName: 'Status',
      width: 120,
      renderCell: ({ value }) => (
        <Chip
          label={value || 'active'}
          color={value === 'revoked' ? 'default' : 'success'}
          size="small"
          sx={{ textTransform: 'capitalize' }}
        />
      ),
    },
    {
      field: 'actions',
      headerName: 'Actions',
      width: 120,
      sortable: false,
      renderCell: ({ row }) => (
        <Box>
          <Tooltip title="Edit Allocation">
            <IconButton
              size="small"
              color="primary"
              onClick={() => openEditSw(row)}
            >
              <EditIcon fontSize="small" />
            </IconButton>
          </Tooltip>
          {row.status !== 'revoked' && (
            <Tooltip title="Revoke License">
              <IconButton
                size="small"
                color="error"
                onClick={() => setRevokeSw({ open: true, row })}
              >
                <SettingsBackupRestoreIcon fontSize="small" />
              </IconButton>
            </Tooltip>
          )}
        </Box>
      ),
    },
  ];

  const filteredHwAllocations = useMemo(() => {
    if (!assetTypeFilter.length) return hwAllocations;
    return hwAllocations.filter((row) => {
      const typeName = row.asset_detail?.asset_type_name || row.asset_detail?.asset_type || '';
      return assetTypeFilter.includes(typeName);
    });
  }, [hwAllocations, assetTypeFilter]);

  return (
    <Box>
      <Typography variant="h6" fontWeight={600} sx={{ mb: 2 }}>
        Asset Allocation
      </Typography>
      <Paper sx={{ borderRadius: 2 }}>
        <Tabs
          value={tab}
          onChange={(_, v) => {
            setTab(v);
            setAssetTypeFilter([]);
          }}
          sx={{ borderBottom: 1, borderColor: 'divider', px: 2 }}
        >
          <Tab label="Hardware Allocation" />
          <Tab label="Software License Allocation" />
        </Tabs>
        <Box sx={{ p: 2 }}>
          <TabPanel value={tab} index={0}>
            <DataTable
              rows={filteredHwAllocations}
              columns={hwColumns}
              loading={hwLoading}
              onRefresh={fetchAll}
              onAdd={() => { setHwForm(EMPTY_HW_FORM); setSelectedCategory(''); setHwDialog(true); }}
              addLabel="Assign Asset"
              refreshLabel="Refresh"
              searchable
              toolbar={
                <TextField
                  select
                  size="small"
                  label="Hardware Asset Type"
                  value={assetTypeFilter}
                  onChange={(e) => setAssetTypeFilter(e.target.value)}
                  SelectProps={{ multiple: true, renderValue: (selected) => (selected.length ? selected.join(', ') : 'All asset types') }}
                  sx={{ minWidth: 240, maxWidth: 420 }}
                >
                  {assetTypeOptions.map((type) => (
                    <MenuItem key={type.id} value={type.name}>
                      {type.name}
                    </MenuItem>
                  ))}
                </TextField>
              }
            />
          </TabPanel>
          <TabPanel value={tab} index={1}>
            <DataTable
              rows={swAllocations}
              columns={swColumns}
              loading={swLoading}
              onRefresh={fetchAll}
              onAdd={() => { setSwForm(EMPTY_SW_FORM); setSwDialog(true); }}
              addLabel="Assign License"
              refreshLabel="Refresh"
              searchable
              toolbar={
                <TextField
                  select
                  size="small"
                  label="Software Asset Type"
                  value={assetTypeFilter}
                  onChange={(e) => setAssetTypeFilter(e.target.value)}
                  SelectProps={{ multiple: true, renderValue: (selected) => (selected.length ? selected.join(', ') : 'All asset types') }}
                  sx={{ minWidth: 240, maxWidth: 420 }}
                >
                  {assetTypeOptions.map((type) => (
                    <MenuItem key={type.id} value={type.name}>
                      {type.name}
                    </MenuItem>
                  ))}
                </TextField>
              }
            />
          </TabPanel>
        </Box>
      </Paper>

      {/* HW Assign Dialog */}
      <Dialog open={hwDialog} onClose={() => setHwDialog(false)} maxWidth="sm" fullWidth fullScreen={fullScreen}>
        <DialogTitle>Assign Asset</DialogTitle>
        <DialogContent sx={{ pt: '12px !important' }}>
          <Grid container spacing={2}>
            <Grid item xs={12}>
              <TextField
                select
                label="Employee"
                fullWidth
                value={hwForm.employee}
                onChange={(e) => setHwForm({ ...hwForm, employee: e.target.value })}
              >
                {employees.map((e) => (
                  <MenuItem key={e.id} value={e.id}>
                    {e.full_name || e.email} ({e.employee_id})
                  </MenuItem>
                ))}
              </TextField>
            </Grid>
            <Grid item xs={12}>
              <TextField
                select
                label="Asset Category"
                fullWidth
                value={selectedCategory}
                onChange={(e) => {
                  setSelectedCategory(String(e.target.value));
                  setHwForm({ ...hwForm, asset: '' });
                }}
              >
                <MenuItem value="">Select Category</MenuItem>
                {assetTypeOptions.map((type) => (
                  <MenuItem key={type.id} value={String(type.id)}>
                    {type.name}
                  </MenuItem>
                ))}
              </TextField>
            </Grid>
            <Grid item xs={12}>
              <TextField
                select
                label="Available Asset"
                fullWidth
                value={hwForm.asset}
                onChange={(e) => setHwForm({ ...hwForm, asset: e.target.value })}
                disabled={!selectedCategory}
              >
                {filteredAvailableAssets.length === 0 ? (
                  <MenuItem disabled value="">
                    {selectedCategory ? 'No available assets in this category' : 'Select a category first'}
                  </MenuItem>
                ) : (
                  filteredAvailableAssets.map((a) => (
                    <MenuItem key={a.id} value={a.id}>
                      {formatAssetLabel(a)}
                    </MenuItem>
                  ))
                )}
              </TextField>
            </Grid>
            <Grid item xs={12} sm={6}>
              <TextField
                label="Assigned Date"
                type="date"
                fullWidth
                value={hwForm.assigned_date}
                onChange={(e) => setHwForm({ ...hwForm, assigned_date: e.target.value })}
                InputLabelProps={{ shrink: true }}
              />
            </Grid>
            <Grid item xs={12}>
              <TextField
                label="Notes"
                fullWidth
                multiline
                rows={2}
                value={hwForm.notes}
                onChange={(e) => setHwForm({ ...hwForm, notes: e.target.value })}
              />
            </Grid>
          </Grid>
        </DialogContent>
        <DialogActions sx={{ px: 3, pb: 2 }}>
          <Button onClick={() => setHwDialog(false)}>Cancel</Button>
          <Button variant="contained" onClick={handleAssignHw} disabled={savingHw}>
            {savingHw ? 'Assigning...' : 'Assign'}
          </Button>
        </DialogActions>
      </Dialog>

      {/* SW Assign Dialog */}
      <Dialog open={swDialog} onClose={() => setSwDialog(false)} maxWidth="sm" fullWidth fullScreen={fullScreen}>
        <DialogTitle>Assign Software License</DialogTitle>
        <DialogContent sx={{ pt: '12px !important' }}>
          <Grid container spacing={2}>
            <Grid item xs={12}>
              <TextField
                select
                label="Software License"
                fullWidth
                value={swForm.license}
                onChange={(e) => setSwForm({ ...swForm, license: e.target.value })}
              >
                {availableLicenses.map((l) => (
                  <MenuItem key={l.id} value={l.id}>
                    {l.software_name} ({l.is_unlimited ? 'unlimited seats' : `${l.available_seats ?? '?'} seats left`})
                  </MenuItem>
                ))}
              </TextField>
            </Grid>
            <Grid item xs={12} sm={6}>
              <TextField
                select
                label="Assign To"
                fullWidth
                value={swForm.target}
                onChange={(e) =>
                  setSwForm({ ...swForm, target: e.target.value, employee: '', assets: [] })
                }
                helperText={
                  swForm.target === 'asset'
                    ? 'Links the license to laptop / device asset IDs, not an employee'
                    : ' '
                }
              >
                <MenuItem value="employee">Employee</MenuItem>
                <MenuItem value="asset">Laptop / Device</MenuItem>
              </TextField>
            </Grid>
            {swForm.target === 'employee' ? (
              <Grid item xs={12} sm={6}>
                <TextField
                  select
                  label="Employee"
                  fullWidth
                  value={swForm.employee}
                  onChange={(e) => setSwForm({ ...swForm, employee: e.target.value })}
                >
                  {employees.map((e) => (
                    <MenuItem key={e.id} value={e.id}>
                      {e.full_name || e.email}
                    </MenuItem>
                  ))}
                </TextField>
              </Grid>
            ) : (
              <Grid item xs={12}>
                <TextField
                  select
                  label="Laptops / Devices"
                  fullWidth
                  value={swForm.assets}
                  onChange={(e) =>
                    setSwForm({
                      ...swForm,
                      assets: typeof e.target.value === 'string'
                        ? e.target.value.split(',')
                        : e.target.value,
                    })
                  }
                  SelectProps={{
                    multiple: true,
                    renderValue: (selected) =>
                      selected.length
                        ? `${selected.length} device${selected.length > 1 ? 's' : ''} selected`
                        : 'Select laptop / device asset IDs',
                  }}
                  helperText={`${hardwareAssets.length} hardware asset(s) available`}
                >
                  {hardwareAssets.length === 0 ? (
                    <MenuItem disabled value="">
                      No hardware assets found
                    </MenuItem>
                  ) : (
                    hardwareAssets.map((a) => (
                      <MenuItem key={a.id} value={a.id}>
                        {formatAssetLabel(a)}
                      </MenuItem>
                    ))
                  )}
                </TextField>
              </Grid>
            )}
            <Grid item xs={12} sm={6}>
              <TextField
                label="Assigned Date"
                type="date"
                required
                fullWidth
                value={swForm.assigned_date}
                onChange={(e) => setSwForm({ ...swForm, assigned_date: e.target.value })}
                InputLabelProps={{ shrink: true }}
                error={!swForm.assigned_date}
                helperText={!swForm.assigned_date ? 'Select the assignment date' : ' '}
              />
            </Grid>
            <Grid item xs={12}>
              <TextField
                label="Notes"
                fullWidth
                multiline
                rows={2}
                value={swForm.notes}
                onChange={(e) => setSwForm({ ...swForm, notes: e.target.value })}
              />
            </Grid>
          </Grid>
        </DialogContent>
        <DialogActions sx={{ px: 3, pb: 2 }}>
          <Button onClick={() => setSwDialog(false)}>Cancel</Button>
          <Button
            variant="contained"
            onClick={handleAssignSw}
            disabled={
              savingSw ||
              !swForm.license ||
              !swForm.assigned_date ||
              (swForm.target === 'employee' && !swForm.employee) ||
              (swForm.target === 'asset' && !swForm.assets.length)
            }
          >
            {savingSw ? 'Assigning...' : 'Assign'}
          </Button>
        </DialogActions>
      </Dialog>

      {/* SW Edit Dialog */}
      <Dialog open={swEditDialog} onClose={() => setSwEditDialog(false)} maxWidth="sm" fullWidth fullScreen={fullScreen}>
        <DialogTitle>Edit License Allocation</DialogTitle>
        <DialogContent sx={{ pt: '12px !important' }}>
          <Grid container spacing={2}>
            <Grid item xs={12}>
              {swEditForm.target === 'asset' ? (
                <TextField
                  label="Laptop / Device"
                  fullWidth
                  value={swEditForm.asset_label}
                  disabled
                  helperText="This license is linked to a device asset ID"
                />
              ) : (
                <TextField
                  select
                  label="Employee"
                  fullWidth
                  value={swEditForm.employee}
                  onChange={(e) => setSwEditForm({ ...swEditForm, employee: e.target.value })}
                >
                  {employees.map((e) => (
                    <MenuItem key={e.id} value={e.id}>
                      {e.full_name || e.email}
                    </MenuItem>
                  ))}
                </TextField>
              )}
            </Grid>
            <Grid item xs={12} sm={6}>
              <TextField
                label="Assigned Date"
                type="date"
                required
                fullWidth
                value={swEditForm.assigned_date}
                onChange={(e) => setSwEditForm({ ...swEditForm, assigned_date: e.target.value })}
                InputLabelProps={{ shrink: true }}
                error={!swEditForm.assigned_date}
                helperText={!swEditForm.assigned_date ? 'Select the assignment date' : ' '}
              />
            </Grid>
            <Grid item xs={12}>
              <TextField
                label="Notes"
                fullWidth
                multiline
                rows={2}
                value={swEditForm.notes}
                onChange={(e) => setSwEditForm({ ...swEditForm, notes: e.target.value })}
              />
            </Grid>
          </Grid>
        </DialogContent>
        <DialogActions sx={{ px: 3, pb: 2 }}>
          <Button onClick={() => setSwEditDialog(false)}>Cancel</Button>
          <Button
            variant="contained"
            onClick={handleUpdateSw}
            disabled={savingSwEdit || !swEditForm.assigned_date}
          >
            {savingSwEdit ? 'Saving...' : 'Save'}
          </Button>
        </DialogActions>
      </Dialog>

      {/* QR Code Label Dialog */}
      <Dialog open={qrDialog.open} onClose={() => setQrDialog({ open: false, data: null, asset: null })} maxWidth="xs" fullWidth>
        <DialogTitle>Asset QR Label</DialogTitle>
        <DialogContent>
          <Box sx={{ textAlign: 'center', py: 2 }} ref={qrRef}>
            <Typography variant="h6" fontWeight={700} sx={{ mb: 2 }}>
              Asset: {qrDialog.asset}
            </Typography>
            {qrDialog.data && (
              <QRCodeSVG
                value={qrDialog.data}
                size={200}
                level="M"
                includeMargin
              />
            )}
            <Typography variant="caption" display="block" sx={{ mt: 1, color: 'text.secondary' }}>
              Scan to view allocation details
            </Typography>
          </Box>
        </DialogContent>
        <DialogActions sx={{ px: 3, pb: 2 }}>
          <Button
            startIcon={<PrintIcon />}
            variant="contained"
            onClick={handlePrintQR}
          >
            Print Label
          </Button>
          <Button onClick={() => setQrDialog({ open: false, data: null, asset: null })}>
            Close
          </Button>
        </DialogActions>
      </Dialog>

      {/* Recover Confirm */}
      <ConfirmDialog
        open={recoverHw.open}
        title="Recover Asset"
        message={`Mark this asset allocation as recovered?`}
        onConfirm={handleRecoverHw}
        onCancel={() => setRecoverHw({ open: false, row: null })}
        confirmLabel="Recover"
        confirmColor="warning"
      />

      {/* Delete Allocation Confirm */}
      <ConfirmDialog
        open={deleteHw.open}
        title="Delete Allocation"
        message={`Delete this allocation? The asset will be returned to available if it is still active.`}
        onConfirm={handleDeleteHw}
        onCancel={() => setDeleteHw({ open: false, row: null })}
        confirmLabel="Delete"
        confirmColor="error"
      />

      {/* Revoke Confirm */}
      <ConfirmDialog
        open={revokeSw.open}
        title="Revoke License"
        message={`Revoke this software license allocation?`}
        onConfirm={handleRevokeSw}
        onCancel={() => setRevokeSw({ open: false, row: null })}
        confirmLabel="Revoke"
        confirmColor="error"
      />

      <Snackbar
        open={snack.open}
        autoHideDuration={4000}
        onClose={() => setSnack({ ...snack, open: false })}
      >
        <Alert severity={snack.severity} onClose={() => setSnack({ ...snack, open: false })}>
          {snack.msg}
        </Alert>
      </Snackbar>
    </Box>
  );
}

export default AssetAllocation;
