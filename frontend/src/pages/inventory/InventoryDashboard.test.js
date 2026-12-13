import { render, screen } from '@testing-library/react';
import api from '../../api/axios';
import InventoryDashboard from './InventoryDashboard';

jest.mock('../../api/axios', () => ({ __esModule: true, default: { get: jest.fn() } }));
jest.mock('react-router-dom', () => ({ useNavigate: () => jest.fn() }), { virtual: true });

beforeAll(() => {
  global.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} };
});

test('device-based licences show who holds the enrolled devices', async () => {
  const stats = {
    total_assets: 0,
    status_counts: {},
    assets_by_type: [],
    assets_by_organisation: [],
    software_licenses: { total_licenses: 1, total_seats: 100, used_seats: 93, available_seats: 7, unlimited_licenses: 0 },
    license_usage: [{
      id: 1, software_name: 'SureMDM', is_unlimited: false, total_seats: 100, used_seats: 93, available_seats: 7, organisations: [],
      device_usage: { source: 'SureMDM', no_agent: 14, used: 93, issued: 31, not_issued: 10, not_in_register: 52, duplicate: 0, synced_at: '2026-12-11T16:26:03Z' },
    }],
  };
  api.get.mockImplementation((url) => Promise.resolve({ data: url.includes('dashboard-stats') ? stats : [] }));

  render(<InventoryDashboard />);

  expect(await screen.findByText('93/100 (93%)')).toBeInTheDocument();
  expect(screen.getByText('Issued').textContent).toBe('Issued 31');
  expect(screen.getByText('Not issued').textContent).toBe('Not issued 10');
  expect(screen.getByText('Not in asset register').textContent).toBe('Not in asset register 52');
  expect(screen.queryByText('Duplicate enrolment')).not.toBeInTheDocument();
  expect(screen.getByText(/93 devices enrolled in SureMDM · 14 more listed without an agent/)).toBeInTheDocument();
});

test('a licence without a seat count shows usage, source and expiry', async () => {
  const stats = {
    total_assets: 0,
    status_counts: {},
    assets_by_type: [],
    assets_by_organisation: [],
    software_licenses: { total_licenses: 1, total_seats: 0, used_seats: 0, available_seats: 0, unlimited_licenses: 0 },
    license_usage: [{
      id: 2, software_name: 'Trellix', is_unlimited: false, total_seats: 0, used_seats: 40, available_seats: 0, organisations: [],
      expiry_date: '2020-01-01',
      sync: { source: 'Trellix', licence_api: false, overrides: [] },
      device_usage: { source: 'Trellix', no_agent: 2, used: 40, issued: 30, not_issued: 5, not_in_register: 5, duplicate: 0, synced_at: '2026-12-11T16:26:03Z' },
    }],
  };
  api.get.mockImplementation((url) => Promise.resolve({ data: url.includes('dashboard-stats') ? stats : [] }));

  render(<InventoryDashboard />);

  expect(await screen.findByText('40 in use · seat count not set')).toBeInTheDocument();
  expect(screen.getAllByText('Trellix').length).toBeGreaterThan(1);
  expect(screen.getByText(/^Expired /)).toBeInTheDocument();
  expect(screen.getByText('Issued').textContent).toBe('Issued 30');
});
