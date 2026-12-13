import React, { useState, useEffect, useCallback, useMemo } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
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
  FormControlLabel,
  Checkbox,
  useMediaQuery,
  useTheme,
} from '@mui/material';
import EditIcon from '@mui/icons-material/Edit';
import DeleteIcon from '@mui/icons-material/Delete';
import ContentCopyIcon from '@mui/icons-material/ContentCopy';
import SyncIcon from '@mui/icons-material/Sync';
import DataTable from '../../components/common/DataTable';
import ConfirmDialog from '../../components/common/ConfirmDialog';
import api from '../../api/axios';

const CONDITION_CHOICES = ['Good', 'Fair', 'Poor'];
const SYSTEM_ASSET_ATTRIBUTE_NAMES = new Set(['asset id', 'asset type', 'status', 'availability status', 'condition']);

const AVAILABILITY_STATUS_COLORS = {
  'In Stock': 'success',
  Issued: 'primary',
  'Under Repair': 'warning',
  Retired: 'default',
  'Reserved Stock': 'warning',
};

const getAvailabilityStatusLabel = (row) => {
  const rawValue = row.availability_status
    || row.asset_detail?.availability_status
    || row.asset_detail?.attribute_values_with_names?.['Availability Status']
    || row.asset_detail?.attribute_values?.['Availability Status']
    || row.asset_detail?.attribute_values?.availability_status
    || row.asset_detail?.attribute_values?.['10']
    || '';

  const normalized = String(rawValue || '').trim().toLowerCase();
  if (normalized === 'in stock') return 'In Stock';
  if (normalized === 'issued') return 'Issued';
  if (normalized === 'under repair') return 'Under Repair';
  if (normalized === 'retired') return 'Retired';
  if (normalized === 'reserved stock') return 'Reserved Stock';
  return 'Reserved Stock';
};

const EMPTY_ASSET = {
  organisation: '',
  location: '',
  asset_type: '',
  asset_id: '',
  serial_number: '',
  vendor: '',
  purchase_date: '',
  purchase_cost: '',
  status: 'available',
  attribute_values: { condition: 'Good' },
};

const EMPTY_LICENSE = {
  organisations: [],
  software_name: '',
  license_key: '',
  is_unlimited: false,
  total_seats: '',
  vendor: '',
  purchase_date: '',
  expiry_date: '',
  license_type: '',
  status: 'active',
  notes: '',
};

const LICENSE_STATUS_CHOICES = [
  { value: 'active', label: 'Active', color: 'success' },
  { value: 'expired', label: 'Expired', color: 'error' },
  { value: 'revoked', label: 'Revoked', color: 'default' },
];

const LICENSE_TYPE_LABELS = {
  perpetual: 'Perpetual',
  subscription: 'Subscription',
  trial: 'Trial',
  open_source: 'Open Source',
};

const formatSyncedAt = (value) => {
  if (!value) return '';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleString();
};

// Compare a licence form value with the value the MDM reported.
const sameAsMdm = (field, formValue, mdmValue) => {
  if (field === 'total_seats') return Number(formValue) === Number(mdmValue);
  return String(formValue ?? '') === String(mdmValue ?? '');
};

const getOrganisationLogoUrl = (logo) => {
  if (!logo) return '';
  if (/^https?:\/\//i.test(logo)) return logo;
  const apiHost = process.env.REACT_APP_API_HOST || window.location.hostname || 'localhost';
  return `http://${apiHost}:8000${logo.startsWith('/') ? logo : `/${logo}`}`;
};

function TabPanel({ value, index, children }) {
  return value === index ? <Box sx={{ pt: 2 }}>{children}</Box> : null;
}

function Assets() {
  const theme = useTheme();
  const fullScreen = useMediaQuery(theme.breakpoints.down('sm'));
  const navigate = useNavigate();
  const [tab, setTab] = useState(0);

  // Hardware
  const [assets, setAssets] = useState([]);
  const [assetLoading, setAssetLoading] = useState(false);
  const [assetDialog, setAssetDialog] = useState(false);
  const [editAsset, setEditAsset] = useState(null);
  const [assetForm, setAssetForm] = useState(EMPTY_ASSET);
  const [savingAsset, setSavingAsset] = useState(false);
  const [confirmAsset, setConfirmAsset] = useState({ open: false, row: null });
  const [bulkDialog, setBulkDialog] = useState(false);
  const [bulkAssetTypeIds, setBulkAssetTypeIds] = useState([]);
  const [bulkFile, setBulkFile] = useState(null);
  const [bulkBusy, setBulkBusy] = useState(false);

  // Software
  const [licenses, setLicenses] = useState([]);
  const [licenseLoading, setLicenseLoading] = useState(false);
  const [licenseDialog, setLicenseDialog] = useState(false);
  const [editLicense, setEditLicense] = useState(null);
  const [licenseForm, setLicenseForm] = useState(EMPTY_LICENSE);
  const [savingLicense, setSavingLicense] = useState(false);
  const [confirmLicense, setConfirmLicense] = useState({ open: false, row: null });
  const [syncingMdm, setSyncingMdm] = useState(false);

  const [assetTypes, setAssetTypes] = useState([]);
  const [organisations, setOrganisations] = useState([]);
  const [locations, setLocations] = useState([]);
  const [assetAttributes, setAssetAttributes] = useState([]);
  const [attributeRequirements, setAttributeRequirements] = useState([]);
  const [licenseTypeChoices, setLicenseTypeChoices] = useState([]);
  const [hardwareAssetTypeFilter] = useState([]);
  const [softwareAssetTypeFilter, setSoftwareAssetTypeFilter] = useState([]);
  const [selectedHwTypeName, setSelectedHwTypeName] = useState('');
  const [selectedOrganisationId, setSelectedOrganisationId] = useState('');

  const [snack, setSnack] = useState({ open: false, msg: '', severity: 'success' });
  const showSnack = (msg, severity = 'success') => setSnack({ open: true, msg, severity });

  const [searchParams] = useSearchParams();

  // Support drill-down links from the Inventory Dashboard, e.g.
  // /inventory/assets?type=Laptop&organisation_id=3
  useEffect(() => {
    const typeParam = searchParams.get('type');
    const orgParam = searchParams.get('organisation_id');
    if (typeParam) {
      setSelectedHwTypeName(typeParam);
      setTab(0);
    }
    if (orgParam) {
      setSelectedOrganisationId(orgParam);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const hardwareAssetTypeOptions = useMemo(
    () => assetTypes.filter((type) => type.asset_type === 'hardware'),
    [assetTypes]
  );
  const softwareAssetTypeOptions = useMemo(
    () => assetTypes.filter((type) => type.asset_type === 'software'),
    [assetTypes]
  );

  const filteredAssets = useMemo(() => {
    let rows = assets;
    if (hardwareAssetTypeFilter.length) {
      rows = rows.filter((row) => {
        const typeName = row.asset_type_name || row.asset_type || '';
        return hardwareAssetTypeFilter.includes(typeName);
      });
    }
    if (selectedHwTypeName) {
      rows = rows.filter((row) => {
        const typeName = row.asset_type_name || row.asset_type || '';
        return typeName === selectedHwTypeName;
      });
    }
    return rows;
  }, [assets, hardwareAssetTypeFilter, selectedHwTypeName]);

  const filteredLicenses = useMemo(() => {
    if (!softwareAssetTypeFilter.length) return licenses;
    return licenses.filter((row) => {
      const typeName = row.asset_type_name || row.asset_type || row.license_type || row.software_name || '';
      return softwareAssetTypeFilter.includes(typeName);
    });
  }, [licenses, softwareAssetTypeFilter]);

  const selectedOrganisation = useMemo(
    () => organisations.find((org) => String(org.id) === String(selectedOrganisationId)) || null,
    [organisations, selectedOrganisationId]
  );

  const organisationById = useMemo(() => {
    const map = new Map();
    organisations.forEach((org) => {
      map.set(String(org.id), org);
    });
    return map;
  }, [organisations]);

  const locationOptions = useMemo(() => {
    if (!assetForm.organisation) return locations;
    return locations.filter((location) => String(location.organisation) === String(assetForm.organisation));
  }, [locations, assetForm.organisation]);

  const fetchChoices = useCallback(async () => {
    try {
      const [typesRes, licenseTypeRes] = await Promise.all([
        api.get('/inventory/asset-types/'),
        api.get('/inventory/form-choices/license-type-choices/'),
      ]);
      setAssetTypes(Array.isArray(typesRes.data) ? typesRes.data : typesRes.data.results || []);
      setLicenseTypeChoices(Array.isArray(licenseTypeRes.data) ? licenseTypeRes.data : []);
    } catch {
      showSnack('Failed to load form options.', 'error');
    }
  }, []);

  const fetchAssetAttributes = useCallback(async () => {
    try {
      const res = await api.get('/inventory/asset-attributes/');
      setAssetAttributes(Array.isArray(res.data) ? res.data : res.data.results || []);
    } catch {
      showSnack('Failed to load asset attributes.', 'error');
    }
  }, []);

  const fetchAttributeRequirements = useCallback(async () => {
    try {
      const res = await api.get('/inventory/asset-type-requirements/');
      setAttributeRequirements(Array.isArray(res.data) ? res.data : res.data.results || []);
    } catch {
      showSnack('Failed to load inventory field rules.', 'error');
    }
  }, []);

  const fetchLocations = useCallback(async (organisationId) => {
    if (!organisationId) {
      setLocations([]);
      return;
    }
    try {
      const res = await api.get(`/organisations/${organisationId}/locations/`);
      setLocations(Array.isArray(res.data) ? res.data : res.data.results || []);
    } catch {
      showSnack('Failed to load organisation locations.', 'error');
      setLocations([]);
    }
  }, []);

  const fetchAssets = useCallback(async () => {
    setAssetLoading(true);
    try {
      const params = new URLSearchParams({ source: 'portal' });
      if (selectedOrganisationId) params.set('organisation_id', selectedOrganisationId);
      const res = await api.get(`/inventory/assets/?${params.toString()}`);
      const data = Array.isArray(res.data) ? res.data : res.data.results || [];
      setAssets(data.map((a) => ({ ...a, id: a.id || a.asset_id })));
    } catch {
      showSnack('Failed to load assets.', 'error');
    } finally {
      setAssetLoading(false);
    }
  }, [selectedOrganisationId]);

  const fetchLicenses = useCallback(async () => {
    setLicenseLoading(true);
    try {
      const params = new URLSearchParams();
      if (selectedOrganisationId) params.set('organisation_id', selectedOrganisationId);
      const res = await api.get(`/inventory/software-licenses/${params.toString() ? `?${params.toString()}` : ''}`);
      const data = Array.isArray(res.data) ? res.data : res.data.results || [];
      setLicenses(data.map((l) => ({ ...l, id: l.id || l.pk })));
    } catch {
      showSnack('Failed to load licenses.', 'error');
    } finally {
      setLicenseLoading(false);
    }
  }, [selectedOrganisationId]);

  useEffect(() => {
    fetchChoices();
    fetchAssetAttributes();
    fetchAttributeRequirements();
    fetchAssets();
    fetchLicenses();
  }, [fetchChoices, fetchAssetAttributes, fetchAttributeRequirements, fetchAssets, fetchLicenses]);

  useEffect(() => {
    (async () => {
      try {
        const res = await api.get('/organisations/');
        setOrganisations(Array.isArray(res.data) ? res.data : res.data.results || []);
      } catch {
        showSnack('Failed to load organisations.', 'error');
      }
    })();
  }, []);

  useEffect(() => {
    if (assetForm.organisation) {
      fetchLocations(assetForm.organisation);
    } else {
      setLocations([]);
    }
  }, [assetForm.organisation, fetchLocations]);

  const selectedAssetType = useMemo(
    () => assetTypes.find((type) => type.name === assetForm.asset_type),
    [assetForm.asset_type, assetTypes]
  );

  const configuredAssetAttributes = useMemo(() => {
    if (!selectedAssetType) return [];
    return assetAttributes.filter((attr) => {
      if (SYSTEM_ASSET_ATTRIBUTE_NAMES.has(attr.name.trim().toLowerCase())) {
        return false;
      }
      const linkedTypes = attr.asset_types || [];
      return (
        attr.is_common ||
        linkedTypes.length === 0 ||
        linkedTypes.map(String).includes(String(selectedAssetType.id))
      );
    });
  }, [assetAttributes, selectedAssetType]);

  const selectedAssetTypeRequirements = useMemo(() => {
    if (!selectedAssetType) return [];
    return attributeRequirements.filter((req) => String(req.asset_type) === String(selectedAssetType.id));
  }, [attributeRequirements, selectedAssetType]);

  const requirementByAttributeId = useMemo(() => {
    const map = new Map();
    selectedAssetTypeRequirements.forEach((req) => {
      map.set(String(req.attribute), req);
    });
    return map;
  }, [selectedAssetTypeRequirements]);

  const getAttributeKey = (attr) => String(attr.id);

  const getAttributeValue = (attr) => {
    const values = assetForm.attribute_values || {};
    return values[getAttributeKey(attr)] ?? values[attr.name] ?? '';
  };

  const updateAttributeValue = (attr, value) => {
    setAssetForm((prev) => ({
      ...prev,
      attribute_values: {
        ...(prev.attribute_values || {}),
        [getAttributeKey(attr)]: value,
      },
    }));
  };

  const getConditionValue = () => assetForm.attribute_values?.condition || 'Good';

  const updateConditionValue = (value) => {
    setAssetForm((prev) => ({
      ...prev,
      attribute_values: {
        ...(prev.attribute_values || {}),
        condition: value,
      },
    }));
  };

  const getAvailabilityStatusValue = () =>
    assetForm.attribute_values?.['10']
    || assetForm.attribute_values?.['Availability Status']
    || 'In Stock';

  const updateAvailabilityStatusValue = (value) => {
    setAssetForm((prev) => ({
      ...prev,
      attribute_values: {
        ...(prev.attribute_values || {}),
        '10': value,
        'Availability Status': value,
      },
    }));
  };

  const buildAssetPayload = () => {
    const payload = {
      asset_type: assetForm.asset_type,
      organisation: assetForm.organisation || null,
      location: assetForm.location || null,
      asset_id: assetForm.asset_id,
      serial_number: assetForm.serial_number,
      vendor: assetForm.vendor,
      status: assetForm.status || 'available',
      attribute_values: {
        ...(assetForm.attribute_values || {}),
        condition: getConditionValue(),
      },
    };

    if (assetForm.purchase_date) {
      payload.purchase_date = assetForm.purchase_date;
    }
    if (assetForm.purchase_cost !== '') {
      payload.purchase_cost = assetForm.purchase_cost;
    }

    return payload;
  };

  const getErrorMessage = (err) => {
    const data = err.response?.data;
    if (!data) return 'Save failed.';
    if (typeof data === 'string') return data;
    if (data.detail) return data.detail;
    const firstField = Object.keys(data)[0];
    const firstValue = data[firstField];
    const message = Array.isArray(firstValue) ? firstValue.join(' ') : firstValue;
    return firstField ? `${firstField}: ${message}` : 'Save failed.';
  };

  const renderAttributeField = (attr) => {
    const value = getAttributeValue(attr);

    if (attr.field_type === 'boolean') {
      return (
        <FormControlLabel
          control={
            <Checkbox
              checked={Boolean(value)}
              onChange={(e) => updateAttributeValue(attr, e.target.checked)}
            />
          }
          label={attr.name}
        />
      );
    }

    return (
      <TextField
        select={attr.field_type === 'select'}
        label={attr.name}
        type={attr.field_type === 'number' || attr.field_type === 'date' ? attr.field_type : 'text'}
        fullWidth
        value={value}
        onChange={(e) => updateAttributeValue(attr, e.target.value)}
        InputLabelProps={attr.field_type === 'date' ? { shrink: true } : undefined}
      >
        {attr.field_type === 'select' &&
          (attr.options || []).map((option) => (
            <MenuItem key={option} value={option}>
              {option}
            </MenuItem>
          ))}
      </TextField>
    );
  };

  const validateAssetForm = () => {
    const missing = [];
    selectedAssetTypeRequirements.forEach((req) => {
      if (req.requirement !== 'mandatory') return;
      const value = getAttributeValue({ id: req.attribute, name: req.attribute_name });
      if (value === '' || value === null || value === undefined) {
        missing.push(req.attribute_name);
      }
    });
    return missing;
  };

  // Asset handlers
  const openAddAsset = () => {
    setEditAsset(null);
    setAssetForm(EMPTY_ASSET);
    setLocations([]);
    setAssetDialog(true);
  };

  const openBulkUpload = () => {
    setBulkAssetTypeIds([]);
    setBulkFile(null);
    setBulkDialog(true);
  };

  const openEditAsset = useCallback((row) => {
    setEditAsset(row);
    setAssetForm({
      asset_type: row.asset_type_name || row.asset_type || '',
      organisation: row.organisation_detail?.id
        ? String(row.organisation_detail.id)
        : row.organisation
          ? String(row.organisation)
          : '',
      location: row.location_detail?.id
        ? String(row.location_detail.id)
        : row.location
          ? String(row.location)
          : '',
      asset_id: row.asset_id || '',
      serial_number: row.serial_number || '',
      vendor: row.vendor || '',
      purchase_date: row.purchase_date || '',
      purchase_cost: row.purchase_cost || '',
      status: row.status || 'available',
      attribute_values: {
        condition: 'Good',
        ...(row.attribute_values || {}),
        '10': getAvailabilityStatusLabel(row),
        'Availability Status': getAvailabilityStatusLabel(row),
      },
    });
    setAssetDialog(true);
  }, []);

  const handleSaveAsset = async () => {
    const missingFields = validateAssetForm();
    if (missingFields.length) {
      showSnack(`Missing mandatory fields: ${missingFields.join(', ')}`, 'error');
      return;
    }
    setSavingAsset(true);
    try {
      const payload = buildAssetPayload();
      if (editAsset) {
        await api.patch(`/inventory/assets/${editAsset.id}/`, payload);
        showSnack('Asset updated.');
      } else {
        await api.post('/inventory/assets/', payload);
        showSnack('Asset added.');
      }
      setAssetDialog(false);
      fetchAssets();
    } catch (err) {
      showSnack(getErrorMessage(err), 'error');
    } finally {
      setSavingAsset(false);
    }
  };

  const handleDeleteAsset = async () => {
    try {
      await api.delete(`/inventory/assets/${confirmAsset.row.id}/`);
      showSnack('Asset deleted.');
      fetchAssets();
    } catch {
      showSnack('Delete failed.', 'error');
    } finally {
      setConfirmAsset({ open: false, row: null });
    }
  };

  const downloadBulkTemplate = async () => {
    try {
      setBulkBusy(true);
      const params = new URLSearchParams();
      if (bulkAssetTypeIds.length) {
        params.set('asset_type_ids', bulkAssetTypeIds.join(','));
      }
      const res = await api.get(`/inventory/assets/bulk-template/${params.toString() ? `?${params.toString()}` : ''}`, {
        responseType: 'blob',
      });
      const blob = new Blob([res.data], {
        type: res.headers['content-type'] || 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
      });
      const link = document.createElement('a');
      const url = window.URL.createObjectURL(blob);
      link.href = url;
      link.download = 'asset-bulk-upload-template.xlsx';
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.URL.revokeObjectURL(url);
      showSnack('Template downloaded.');
    } catch (err) {
      showSnack(err.response?.data?.detail || 'Template download failed.', 'error');
    } finally {
      setBulkBusy(false);
    }
  };

  const handleBulkUpload = async () => {
    if (!bulkFile) {
      showSnack('Choose an Excel file first.', 'error');
      return;
    }
    try {
      setBulkBusy(true);
      const formData = new FormData();
      formData.append('file', bulkFile);
      const res = await api.post('/inventory/assets/bulk-upload/', formData, {
        headers: { 'Content-Type': 'multipart/form-data' },
      });
      showSnack(`Bulk upload complete: ${res.data.created || 0} created, ${res.data.updated || 0} updated.`);
      setBulkDialog(false);
      setBulkFile(null);
      fetchAssets();
    } catch (err) {
      const errors = err.response?.data?.errors;
      showSnack(
        errors?.length ? errors[0] : err.response?.data?.detail || 'Bulk upload failed.',
        'error'
      );
    } finally {
      setBulkBusy(false);
    }
  };

  // License handlers
  const openAddLicense = () => {
    setEditLicense(null);
    setLicenseForm(EMPTY_LICENSE);
    setLicenseDialog(true);
  };

  const openEditLicense = (row) => {
    setEditLicense(row);
    setLicenseForm({
      software_name: row.software_name || '',
      organisations: (row.organisation_details || []).length
        ? row.organisation_details.map((org) => String(org.id))
        : (row.organisations || []).map(String),
      license_key: row.license_key || '',
      is_unlimited: row.is_unlimited || false,
      total_seats: row.total_seats || '',
      vendor: row.vendor || '',
      purchase_date: row.purchase_date || '',
      expiry_date: row.expiry_date || '',
      license_type: row.license_type || '',
      status: row.status || 'active',
      notes: row.notes || '',
    });
    setLicenseDialog(true);
  };

  const handleSyncMdm = async () => {
    setSyncingMdm(true);
    try {
      const res = await api.post('/inventory/software-licenses/sync-mdm/');
      const results = (res.data?.results || []).filter((item) => !item.error);
      const changed = results.reduce((total, item) => total + (item.changed || []).length, 0);
      const kept = results.reduce((total, item) => total + (item.skipped_overrides || []).length, 0);
      const created = results.filter((item) => item.created).map((item) => item.software_name);
      const sources = [...new Set(results.map((item) => item.source))].join(' and ');
      let message = changed
        ? `Synced from ${sources}: ${changed} field${changed === 1 ? '' : 's'} updated.`
        : `Synced from ${sources}: already up to date.`;
      if (created.length) message += ` Added ${created.join(', ')}: enter its seat count and expiry.`;
      if (kept) message += ` ${kept} manually edited field${kept === 1 ? '' : 's'} kept.`;
      const errors = res.data?.errors || [];
      showSnack(errors.length ? `${message} ${errors.join('; ')}` : message, errors.length ? 'warning' : 'success');
      fetchLicenses();
    } catch (err) {
      showSnack(err.response?.data?.detail || 'Licence sync failed.', 'error');
    } finally {
      setSyncingMdm(false);
    }
  };

  // Helper text for a field the MDM also reports: where the value comes from,
  // and a one-click way back to the MDM value after a manual change.
  const mdmSync = editLicense?.mdm_sync;
  const mdmHelper = (field, format = (value) => value) => {
    if (!mdmSync || !(field in (mdmSync.values || {}))) return undefined;
    const mdmValue = mdmSync.values[field];
    if (sameAsMdm(field, licenseForm[field], mdmValue)) return `From ${mdmSync.source}`;
    return (
      <span>
        Set manually, not synced. {mdmSync.source} says {format(mdmValue)}.{' '}
        <Box
          component="button"
          type="button"
          onClick={() => setLicenseForm((form) => ({ ...form, [field]: mdmValue }))}
          sx={{
            p: 0, border: 0, background: 'none', cursor: 'pointer',
            color: 'primary.main', font: 'inherit', textDecoration: 'underline',
          }}
        >
          Use {mdmSync.source} value
        </Box>
      </span>
    );
  };

  const buildLicensePayload = () => {
    const payload = { ...licenseForm };
    if (payload.is_unlimited || payload.total_seats === '') {
      delete payload.total_seats;
    }
    // license_type (a ChoiceField) and the date fields reject an empty
    // string - they must be omitted entirely to fall back to their default
    // or null, unlike plain text fields which accept blank values.
    ['license_type', 'purchase_date', 'expiry_date'].forEach((field) => {
      if (payload[field] === '') {
        delete payload[field];
      }
    });
    return payload;
  };

  const handleSaveLicense = async () => {
    setSavingLicense(true);
    try {
      const payload = buildLicensePayload();
      if (editLicense) {
        await api.patch(`/inventory/software-licenses/${editLicense.id}/`, payload);
        showSnack('License updated.');
      } else {
        await api.post('/inventory/software-licenses/', payload);
        showSnack('License added.');
      }
      setLicenseDialog(false);
      fetchLicenses();
    } catch (err) {
      showSnack(err.response?.data?.detail || 'Save failed.', 'error');
    } finally {
      setSavingLicense(false);
    }
  };

  const handleDeleteLicense = async () => {
    try {
      await api.delete(`/inventory/software-licenses/${confirmLicense.row.id}/`);
      showSnack('License deleted.');
      fetchLicenses();
    } catch {
      showSnack('Delete failed.', 'error');
    } finally {
      setConfirmLicense({ open: false, row: null });
    }
  };

  const assetColumns = useMemo(() => [
    {
      field: 'asset_id',
      headerName: 'Asset ID',
      width: 150,
      renderCell: ({ value }) => (
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5, minWidth: 0 }}>
          <Box component="span" sx={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
            {value}
          </Box>
          {value && (
            <Tooltip title="Copy Asset ID">
              <IconButton
                size="small"
                onClick={async (e) => {
                  e.stopPropagation();
                  try {
                    await navigator.clipboard.writeText(String(value));
                    showSnack('Asset ID copied.');
                  } catch {
                    showSnack('Copy failed.', 'error');
                  }
                }}
              >
                <ContentCopyIcon sx={{ fontSize: 15 }} />
              </IconButton>
            </Tooltip>
          )}
        </Box>
      ),
    },
    {
      field: 'organisation_detail',
      headerName: 'Organisation',
      width: 220,
      sortable: false,
      renderCell: ({ row }) => {
        const org = row.organisation_detail || organisationById.get(String(row.organisation?.id || row.organisation)) || null;
        const logoUrl = getOrganisationLogoUrl(org?.logo);
        if (!logoUrl) return org?.name || '--';
        return (
          <Box
            sx={{
              width: '100%',
              minWidth: 0,
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'flex-start',
            }}
          >
            <Box
              component="img"
              src={logoUrl}
              alt={org?.name || 'Organisation logo'}
              title={org?.name || 'Organisation'}
              sx={{
                display: 'block',
                width: '100%',
                maxWidth: 168,
                height: 32,
                objectFit: 'contain',
                objectPosition: 'left center',
                flexShrink: 0,
              }}
            />
          </Box>
        );
      },
    },
    {
      field: 'location_detail',
      headerName: 'Location',
      width: 180,
      valueGetter: (_, row) => row.location_detail?.name || '--',
    },
    { field: 'asset_type_name', headerName: 'Type', width: 120 },
    {
      field: 'availability_status',
      headerName: 'Availability Status',
      width: 160,
      renderCell: ({ value }) => (
        <Chip
          label={value || 'Reserved Stock'}
          color={AVAILABILITY_STATUS_COLORS[value] || 'default'}
          size="small"
        />
      ),
    },
    {
      field: 'actions',
      headerName: 'Actions',
      width: 100,
      sortable: false,
      renderCell: ({ row }) => (
        <Box>
          <Tooltip title="Edit">
            <IconButton size="small" onClick={(e) => { e.stopPropagation(); openEditAsset(row); }}>
              <EditIcon fontSize="small" />
            </IconButton>
          </Tooltip>
          <Tooltip title="Delete">
            <IconButton size="small" color="error" onClick={(e) => { e.stopPropagation(); setConfirmAsset({ open: true, row }); }}>
              <DeleteIcon fontSize="small" />
            </IconButton>
          </Tooltip>
        </Box>
      ),
    },
  ], [openEditAsset, organisationById]);

  const licenseColumns = [
    {
      field: 'software_name',
      headerName: 'Software Name',
      flex: 1,
      minWidth: 170,
      renderCell: ({ row, value }) => (
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, minWidth: 0 }}>
          <Box component="span" sx={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>{value}</Box>
          {row.mdm_sync && (
            <Tooltip
              title={
                (row.mdm_sync.licence_api
                  ? `Seats, dates, type and status synced from ${row.mdm_sync.source}`
                  : `Seat usage read from ${row.mdm_sync.source} devices. ${row.mdm_sync.source} does not report seats or expiry, so those are entered here`)
                + (row.mdm_sync.synced_at ? ` (last sync ${formatSyncedAt(row.mdm_sync.synced_at)})` : '')
                + (row.mdm_sync.overrides?.length
                  ? `. Edited manually (not synced): ${row.mdm_sync.overrides.join(', ').replace(/_/g, ' ')}.`
                  : '.')
              }
            >
              <Chip
                icon={<SyncIcon />}
                label={row.mdm_sync.overrides?.length ? `${row.mdm_sync.source} · edited` : row.mdm_sync.source}
                size="small"
                color="info"
                variant="outlined"
              />
            </Tooltip>
          )}
        </Box>
      ),
    },
    {
      field: 'organisation_details',
      headerName: 'Organisations',
      width: 220,
      sortable: false,
      renderCell: ({ row }) => {
        const orgs = row.organisation_details || [];
        if (!orgs.length) return '--';
        return (
          <Box sx={{ width: '100%', minWidth: 0, display: 'flex', flexWrap: 'wrap', gap: 0.5, py: 0.5 }}>
            {orgs.map((org) => (
              <Chip key={org.id} label={org.name} size="small" title={org.name} />
            ))}
          </Box>
        );
      },
    },
    {
      field: 'license_key',
      headerName: 'License Key',
      flex: 1,
      minWidth: 180,
      renderCell: ({ value }) => (
        <Typography variant="body2" sx={{ fontFamily: 'monospace' }}>
          {value ? `${value.slice(0, 8)}${'*'.repeat(8)}` : '--'}
        </Typography>
      ),
    },
    {
      field: 'total_seats',
      headerName: 'Total Seats',
      width: 120,
      type: 'number',
      renderCell: ({ row, value }) => {
        if (row.is_unlimited) return 'Unlimited';
        if (!value) {
          return (
            <Tooltip title="Seat count not entered yet. Edit the licence to add the purchased seat count.">
              <Typography variant="body2" color="warning.main" fontWeight={600}>Not set</Typography>
            </Tooltip>
          );
        }
        return value;
      },
    },
    {
      field: 'used_seats',
      headerName: 'In Use',
      width: 130,
      type: 'number',
      renderCell: ({ row, value }) => {
        const usage = row.device_usage;
        if (!usage) return value ?? '--';
        const details = [
          `${usage.issued} issued to employees`,
          `${usage.not_issued} not issued (in stock, repair or retired)`,
          `${usage.not_in_register} not in the asset register`,
          usage.duplicate ? `${usage.duplicate} duplicate enrolments` : null,
          usage.no_agent ? `${usage.no_agent} listed without an agent (not counted)` : null,
        ].filter(Boolean).join(' · ');
        return (
          <Tooltip title={`${value} devices running the ${usage.source} agent: ${details}`}>
            <Box sx={{ lineHeight: 1.2, textAlign: 'right' }}>
              <Typography variant="body2">{value}</Typography>
              <Typography variant="caption" color="text.secondary">{usage.issued} issued</Typography>
            </Box>
          </Tooltip>
        );
      },
    },
    {
      field: 'available_seats',
      headerName: 'Available',
      width: 110,
      type: 'number',
      renderCell: ({ row, value }) => {
        if (row.is_unlimited) return 'Unlimited';
        return row.total_seats ? value : '--';
      },
    },
    { field: 'expiry_date', headerName: 'Expiry', width: 120 },
    {
      field: 'status',
      headerName: 'Status',
      width: 110,
      renderCell: ({ value }) => {
        const choice = LICENSE_STATUS_CHOICES.find((item) => item.value === value);
        return <Chip label={choice?.label || value || '--'} color={choice?.color || 'default'} size="small" />;
      },
    },
    {
      field: 'actions',
      headerName: 'Actions',
      width: 100,
      sortable: false,
      renderCell: ({ row }) => (
        <Box>
          <Tooltip title="Edit">
            <IconButton size="small" onClick={() => openEditLicense(row)}>
              <EditIcon fontSize="small" />
            </IconButton>
          </Tooltip>
          <Tooltip title="Delete">
            <IconButton size="small" color="error" onClick={() => setConfirmLicense({ open: true, row })}>
              <DeleteIcon fontSize="small" />
            </IconButton>
          </Tooltip>
        </Box>
      ),
    },
  ];

  return (
    <Box>
      <Typography variant="h6" fontWeight={600} sx={{ mb: 2 }}>
        IT Assets
      </Typography>
      <Paper sx={{ borderRadius: 2 }}>
        <Box sx={{ display: 'flex', justifyContent: 'space-between', gap: 2, px: 2, pt: 2, alignItems: 'center' }}>
          <Typography variant="body2" color="text.secondary">
            {selectedOrganisation ? `Viewing ${selectedOrganisation.name}` : 'Viewing all organisations'}
          </Typography>
          <TextField
            select
            size="small"
            label="Organisation"
            value={selectedOrganisationId}
            onChange={(e) => setSelectedOrganisationId(e.target.value)}
            sx={{ minWidth: 260 }}
          >
            <MenuItem value="">All organisations</MenuItem>
            {organisations.map((org) => (
              <MenuItem key={org.id} value={String(org.id)}>
                {org.name}
              </MenuItem>
            ))}
          </TextField>
        </Box>
        <Tabs
          value={tab}
          onChange={(_, v) => setTab(v)}
          sx={{ borderBottom: 1, borderColor: 'divider', px: 2, mt: 1 }}
        >
          <Tab label="Hardware Assets" />
          <Tab label="Software Licenses" />
        </Tabs>
        <Box sx={{ p: 2 }}>
          <TabPanel value={tab} index={0}>
            <Box sx={{ display: 'flex', gap: 2, minWidth: 0 }}>
              <Box sx={{ width: 220, flexShrink: 0, borderRight: 1, borderColor: 'divider', pr: 1 }}>
                <Tabs
                  orientation="vertical"
                  value={selectedHwTypeName}
                  onChange={(_, v) => setSelectedHwTypeName(v)}
                  sx={{ height: '100%' }}
                >
                  <Tab value="" label="All Types" />
                  {hardwareAssetTypeOptions.map((type) => (
                    <Tab key={type.id} value={type.name} label={type.name} />
                  ))}
                </Tabs>
              </Box>
              <Box sx={{ flex: 1, minWidth: 0 }}>
                <DataTable
                  rows={useMemo(() => {
                    // Map attribute values into fields for dynamic columns
                    const attrs = assetAttributes || [];
                    const selectedType = assetTypes.find((t) => t.name === selectedHwTypeName);
                    const relevantAttrs = selectedType
                      ? attrs.filter((attr) => {
                          if (SYSTEM_ASSET_ATTRIBUTE_NAMES.has(attr.name.trim().toLowerCase())) return false;
                          const linkedTypes = attr.asset_types || [];
                          return attr.is_common || linkedTypes.length === 0 || linkedTypes.map(String).includes(String(selectedType.id));
                        })
                      : [];

                    return filteredAssets.map((row) => {
                      const values = row.asset_detail?.attribute_values_with_names || row.asset_detail?.attribute_values || row.attribute_values || {};
                      const mapped = { ...row };
                      mapped.availability_status = getAvailabilityStatusLabel(row);
                      relevantAttrs.forEach((attr) => {
                        const key = `attr_${attr.id}`;
                        mapped[key] = values[String(attr.id)] ?? values[attr.name] ?? values[attr.name.toLowerCase()] ?? '';
                      });
                      return mapped;
                    });
                  }, [filteredAssets, assetAttributes, assetTypes, selectedHwTypeName])}
                  columns={useMemo(() => {
                    // Build columns: base + dynamic attribute columns when a type is selected
                    const base = assetColumns;
                    if (!selectedHwTypeName) return base;
                    const selectedType = assetTypes.find((t) => t.name === selectedHwTypeName);
                    const attrs = assetAttributes || [];
                    const relevantAttrs = attrs.filter((attr) => {
                      if (SYSTEM_ASSET_ATTRIBUTE_NAMES.has(attr.name.trim().toLowerCase())) return false;
                      const linkedTypes = attr.asset_types || [];
                      return (
                        attr.is_common ||
                        linkedTypes.length === 0 ||
                        linkedTypes.map(String).includes(String(selectedType?.id))
                      );
                    });
                    const attrCols = relevantAttrs.map((attr) => ({
                      field: `attr_${attr.id}`,
                      headerName: attr.name,
                      flex: 1,
                      minWidth: 120,
                      renderCell: ({ value }) => value ?? '--',
                    }));
                    return [...base.slice(0, base.length - 1), ...attrCols, base[base.length - 1]];
                  }, [assetColumns, assetAttributes, assetTypes, selectedHwTypeName])}
                  loading={assetLoading}
                  onRefresh={fetchAssets}
                  onRowClick={({ row }) => navigate(`/inventory/assets/${row.id}`)}
                  onAdd={openAddAsset}
                  addLabel="Add Asset"
                  refreshLabel="Refresh"
                  searchable
                  toolbar={
                    <Button variant="outlined" onClick={openBulkUpload}>
                      Bulk Upload
                    </Button>
                  }
                />
              </Box>
            </Box>
          </TabPanel>
          <TabPanel value={tab} index={1}>
            <DataTable
              rows={filteredLicenses}
              columns={licenseColumns}
              loading={licenseLoading}
              onRefresh={fetchLicenses}
              onAdd={openAddLicense}
              addLabel="Add License"
              refreshLabel="Refresh"
              searchable
              toolbar={
                <>
                <TextField
                  select
                  size="small"
                  label="Software Asset Type"
                  value={softwareAssetTypeFilter}
                  onChange={(e) => setSoftwareAssetTypeFilter(e.target.value)}
                  SelectProps={{ multiple: true, renderValue: (selected) => (selected.length ? selected.join(', ') : 'All asset types') }}
                  sx={{ minWidth: 240, maxWidth: 420 }}
                >
                  {softwareAssetTypeOptions.map((type) => (
                    <MenuItem key={type.id} value={type.name}>
                      {type.name}
                    </MenuItem>
                  ))}
                </TextField>
                <Tooltip title="Read licence details and seat usage from SureMDM and Trellix. Fields you edited by hand are kept.">
                  <span>
                    <Button
                      variant="outlined"
                      startIcon={<SyncIcon />}
                      onClick={handleSyncMdm}
                      disabled={syncingMdm}
                      sx={{ height: 40 }}
                    >
                      {syncingMdm ? 'Syncing...' : 'Sync licences'}
                    </Button>
                  </span>
                </Tooltip>
                </>
              }
            />
          </TabPanel>
        </Box>
      </Paper>

      <Dialog open={bulkDialog} onClose={() => setBulkDialog(false)} maxWidth="sm" fullWidth fullScreen={fullScreen}>
        <DialogTitle>Bulk Upload Assets</DialogTitle>
        <DialogContent sx={{ pt: '12px !important' }}>
          <Grid container spacing={2}>
            <Grid item xs={12}>
              <TextField
                select
                label="Asset Types for Template"
                fullWidth
                value={bulkAssetTypeIds}
                onChange={(e) => setBulkAssetTypeIds(typeof e.target.value === 'string' ? e.target.value.split(',') : e.target.value)}
                SelectProps={{
                  multiple: true,
                  renderValue: (selected) => {
                    const names = assetTypes
                      .filter((type) => selected.includes(String(type.id)))
                      .map((type) => type.name);
                    return names.length ? names.join(', ') : 'All asset types';
                  },
                }}
                helperText="Leave blank to generate a template for all asset types."
              >
                {assetTypes.map((type) => (
                  <MenuItem key={type.id} value={String(type.id)}>
                    {type.name}
                  </MenuItem>
                ))}
              </TextField>
            </Grid>
            <Grid item xs={12}>
              <Button variant="outlined" onClick={downloadBulkTemplate} disabled={bulkBusy} fullWidth>
                Download Excel Template
              </Button>
            </Grid>
            <Grid item xs={12}>
              <Button variant="outlined" component="label" fullWidth>
                {bulkFile ? bulkFile.name : 'Choose Filled Excel File'}
                <input
                  hidden
                  type="file"
                  accept=".xlsx"
                  onChange={(e) => setBulkFile(e.target.files?.[0] || null)}
                />
              </Button>
            </Grid>
          </Grid>
        </DialogContent>
        <DialogActions sx={{ px: 3, pb: 2 }}>
          <Button onClick={() => setBulkDialog(false)}>Cancel</Button>
          <Button variant="contained" onClick={handleBulkUpload} disabled={bulkBusy}>
            {bulkBusy ? 'Uploading...' : 'Upload Assets'}
          </Button>
        </DialogActions>
      </Dialog>

      {/* Add/Edit Asset Dialog */}
      <Dialog open={assetDialog} onClose={() => setAssetDialog(false)} maxWidth="sm" fullWidth fullScreen={fullScreen}>
        <DialogTitle>{editAsset ? 'Edit Asset' : 'Add Asset'}</DialogTitle>
        <DialogContent sx={{ pt: '12px !important' }}>
          <Grid container spacing={2}>
            <Grid item xs={12} sm={6}>
              <TextField
                select
                label="Organisation"
                fullWidth
                value={assetForm.organisation}
                onChange={(e) => {
                  const nextOrganisation = e.target.value;
                  setAssetForm({ ...assetForm, organisation: nextOrganisation, location: '' });
                  fetchLocations(nextOrganisation);
                }}
              >
                <MenuItem value="">Unassigned</MenuItem>
                {organisations.map((org) => (
                  <MenuItem key={org.id} value={String(org.id)}>
                    {org.name}
                  </MenuItem>
                ))}
              </TextField>
            </Grid>
            <Grid item xs={12} sm={6}>
              <TextField
                select
                label="Location"
                fullWidth
                value={assetForm.location}
                onChange={(e) => setAssetForm({ ...assetForm, location: e.target.value })}
                disabled={!assetForm.organisation}
              >
                <MenuItem value="">Unassigned</MenuItem>
                {locationOptions.map((location) => (
                  <MenuItem key={location.id} value={String(location.id)}>
                    {location.name}
                  </MenuItem>
                ))}
              </TextField>
            </Grid>
            <Grid item xs={12} sm={6}>
              <TextField
                select
                label="Asset Type"
                fullWidth
                value={assetForm.asset_type}
                onChange={(e) => setAssetForm({ ...assetForm, asset_type: e.target.value })}
              >
                {hardwareAssetTypeOptions.map((t) => (
                  <MenuItem key={t.id} value={t.name}>
                    {t.name}
                  </MenuItem>
                ))}
              </TextField>
            </Grid>
            <Grid item xs={12} sm={6}>
              <TextField
                label="Asset ID"
                fullWidth
                value={assetForm.asset_id}
                onChange={(e) => setAssetForm({ ...assetForm, asset_id: e.target.value })}
                disabled={!!editAsset}
              />
            </Grid>
            {assetForm.asset_type && configuredAssetAttributes.length === 0 && (
              <Grid item xs={12}>
                <Typography variant="body2" color="text.secondary">
                  No attributes are configured for this asset type.
                </Typography>
              </Grid>
            )}
            {configuredAssetAttributes
              .filter((attr) => requirementByAttributeId.get(String(attr.id))?.requirement !== 'hidden')
              .map((attr) => (
                <Grid item xs={12} sm={attr.field_type === 'boolean' ? 12 : 6} key={attr.id}>
                  {renderAttributeField(attr)}
                </Grid>
              ))}
            <Grid item xs={12} sm={6}>
              <TextField
                select
                label="Condition"
                fullWidth
                value={getConditionValue()}
                onChange={(e) => updateConditionValue(e.target.value)}
              >
                {CONDITION_CHOICES.map((condition) => (
                  <MenuItem key={condition} value={condition}>
                    {condition}
                  </MenuItem>
                ))}
              </TextField>
            </Grid>
            <Grid item xs={12} sm={6}>
              <TextField
                select
                label="Availability Status"
                fullWidth
                value={getAvailabilityStatusValue()}
                onChange={(e) => updateAvailabilityStatusValue(e.target.value)}
                helperText={editAsset ? 'Mark as Under Repair if the asset is damaged.' : undefined}
              >
                {Object.keys(AVAILABILITY_STATUS_COLORS).map((option) => (
                  <MenuItem key={option} value={option}>
                    {option}
                  </MenuItem>
                ))}
              </TextField>
            </Grid>
          </Grid>
        </DialogContent>
        <DialogActions sx={{ px: 3, pb: 2 }}>
          <Button onClick={() => setAssetDialog(false)}>Cancel</Button>
          <Button variant="contained" onClick={handleSaveAsset} disabled={savingAsset}>
            {savingAsset ? 'Saving...' : 'Save'}
          </Button>
        </DialogActions>
      </Dialog>

      {/* Add/Edit License Dialog */}
      <Dialog open={licenseDialog} onClose={() => setLicenseDialog(false)} maxWidth="sm" fullWidth fullScreen={fullScreen}>
        <DialogTitle>{editLicense ? 'Edit License' : 'Add License'}</DialogTitle>
        <DialogContent sx={{ pt: '12px !important' }}>
          {mdmSync && mdmSync.licence_api && (
            <Alert severity="info" sx={{ mb: 2 }}>
              Seats, dates, licence type and status are synced from {mdmSync.source}
              {mdmSync.synced_at ? ` (last read ${formatSyncedAt(mdmSync.synced_at)})` : ''}.
              Change any of them here and your value is kept: the sync stops updating that field.
            </Alert>
          )}
          {mdmSync && !mdmSync.licence_api && (
            <Alert severity="info" sx={{ mb: 2 }}>
              Seats in use and who holds each device are read from {mdmSync.source}
              {mdmSync.synced_at ? ` (last read ${formatSyncedAt(mdmSync.synced_at)})` : ''}.
              {' '}{mdmSync.source}&apos;s API does not report the licence itself, so enter the purchased seat count,
              expiry and type here.
            </Alert>
          )}
          <Grid container spacing={2}>
            <Grid item xs={12} sm={6}>
              <TextField
                select
                label="Organisations"
                fullWidth
                value={licenseForm.organisations}
                onChange={(e) => {
                  const value = e.target.value;
                  setLicenseForm({
                    ...licenseForm,
                    organisations: typeof value === 'string' ? value.split(',') : value,
                  });
                }}
                slotProps={{
                  select: {
                    multiple: true,
                    renderValue: (selected) => {
                      const names = organisations
                        .filter((org) => selected.includes(String(org.id)))
                        .map((org) => org.name);
                      return names.length ? names.join(', ') : 'Unassigned';
                    },
                  },
                }}
                helperText="Select every organisation this license can be used by."
              >
                {organisations.map((org) => (
                  <MenuItem key={org.id} value={String(org.id)}>
                    <Checkbox checked={licenseForm.organisations.includes(String(org.id))} size="small" />
                    {org.name}
                  </MenuItem>
                ))}
              </TextField>
            </Grid>
            <Grid item xs={12} sm={6}>
              <TextField
                label="Software Name"
                fullWidth
                value={licenseForm.software_name}
                onChange={(e) => setLicenseForm({ ...licenseForm, software_name: e.target.value })}
              />
            </Grid>
            <Grid item xs={12} sm={6}>
              <TextField
                label="License Key"
                fullWidth
                value={licenseForm.license_key}
                onChange={(e) => setLicenseForm({ ...licenseForm, license_key: e.target.value })}
                helperText="Optional — leave blank if this software doesn't use a license key (e.g. Adobe Reader)."
              />
            </Grid>
            <Grid item xs={12} sm={6}>
              <FormControlLabel
                control={
                  <Checkbox
                    checked={licenseForm.is_unlimited}
                    onChange={(e) => setLicenseForm({ ...licenseForm, is_unlimited: e.target.checked })}
                  />
                }
                label="Unlimited license (no seat limit)"
              />
            </Grid>
            <Grid item xs={12} sm={6}>
              <TextField
                label="Total Seats"
                type="number"
                fullWidth
                value={licenseForm.total_seats}
                onChange={(e) => setLicenseForm({ ...licenseForm, total_seats: e.target.value })}
                disabled={licenseForm.is_unlimited}
                helperText={licenseForm.is_unlimited ? 'Not needed for unlimited licenses.' : mdmHelper('total_seats')}
              />
            </Grid>
            <Grid item xs={12} sm={6}>
              <TextField
                label="Vendor"
                fullWidth
                value={licenseForm.vendor}
                onChange={(e) => setLicenseForm({ ...licenseForm, vendor: e.target.value })}
              />
            </Grid>
            <Grid item xs={12} sm={6}>
              <TextField
                label="Purchase Date"
                type="date"
                fullWidth
                value={licenseForm.purchase_date}
                onChange={(e) => setLicenseForm({ ...licenseForm, purchase_date: e.target.value })}
                InputLabelProps={{ shrink: true }}
                helperText={mdmHelper('purchase_date')}
              />
            </Grid>
            <Grid item xs={12} sm={6}>
              <TextField
                label="Expiry Date"
                type="date"
                fullWidth
                value={licenseForm.expiry_date}
                onChange={(e) => setLicenseForm({ ...licenseForm, expiry_date: e.target.value })}
                InputLabelProps={{ shrink: true }}
                helperText={mdmHelper('expiry_date')}
              />
            </Grid>
            <Grid item xs={12} sm={6}>
              <TextField
                select
                label="License Type"
                fullWidth
                value={licenseForm.license_type}
                onChange={(e) => setLicenseForm({ ...licenseForm, license_type: e.target.value })}
                helperText={mdmHelper('license_type', (value) => LICENSE_TYPE_LABELS[value] || value)}
              >
                {licenseTypeChoices.map((t) => (
                  <MenuItem key={t.value} value={t.value}>
                    {t.label}
                  </MenuItem>
                ))}
              </TextField>
            </Grid>
            <Grid item xs={12} sm={6}>
              <TextField
                select
                label="Status"
                fullWidth
                value={licenseForm.status}
                onChange={(e) => setLicenseForm({ ...licenseForm, status: e.target.value })}
                helperText={mdmHelper('status', (value) => LICENSE_STATUS_CHOICES.find((c) => c.value === value)?.label || value)}
              >
                {LICENSE_STATUS_CHOICES.map((choice) => (
                  <MenuItem key={choice.value} value={choice.value}>
                    {choice.label}
                  </MenuItem>
                ))}
              </TextField>
            </Grid>
            <Grid item xs={12}>
              <TextField
                label="Notes"
                fullWidth
                multiline
                rows={2}
                value={licenseForm.notes}
                onChange={(e) => setLicenseForm({ ...licenseForm, notes: e.target.value })}
              />
            </Grid>
          </Grid>
        </DialogContent>
        <DialogActions sx={{ px: 3, pb: 2 }}>
          <Button onClick={() => setLicenseDialog(false)}>Cancel</Button>
          <Button variant="contained" onClick={handleSaveLicense} disabled={savingLicense}>
            {savingLicense ? 'Saving...' : 'Save'}
          </Button>
        </DialogActions>
      </Dialog>

      <ConfirmDialog
        open={confirmAsset.open}
        title="Delete Asset"
        message={`Delete asset ${confirmAsset.row?.asset_id}?`}
        onConfirm={handleDeleteAsset}
        onCancel={() => setConfirmAsset({ open: false, row: null })}
        confirmLabel="Delete"
      />

      <ConfirmDialog
        open={confirmLicense.open}
        title="Delete License"
        message={`Delete license for ${confirmLicense.row?.software_name}?`}
        onConfirm={handleDeleteLicense}
        onCancel={() => setConfirmLicense({ open: false, row: null })}
        confirmLabel="Delete"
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

export default Assets;
