import { render, screen, within } from '@testing-library/react';
import api from '../../api/axios';
import IntegrationsDashboard from './IntegrationsDashboard';

jest.mock('../../api/axios', () => ({ __esModule: true, default: { get: jest.fn() } }));
jest.mock('react-router-dom', () => ({ useNavigate: () => jest.fn() }), { virtual: true });

beforeAll(() => {
  global.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} };
  Element.prototype.scrollIntoView = jest.fn();
});

const overview = {
  cache_minutes: 15,
  apps: [
    {
      key: 'suremdm', label: 'SureMDM', description: 'Mobile device management', status: null, connected: true,
      fetched_at: '2026-12-12T10:00:00Z',
      metrics: { devices: 93 },
      licence: { total_seats: 100, used_seats: 93, available_seats: 7, expiry_date: '2026-12-16',
        device_usage: { issued: 31, not_issued: 10, not_in_register: 51, duplicate: 1, no_agent: 0 } },
      charts: { last_seen: [{ name: 'Last 24 hours', count: 33 }], categories: [], manufacturers: [], models: [] },
    },
    {
      key: 'trellix', label: 'Trellix', description: 'Endpoint security', status: null, connected: true,
      metrics: { devices: 182, with_agent: 168, without_agent: 14, events_30d: 500, events_capped: true, threat_devices_30d: 20 },
      licence: { total_seats: 675, used_seats: 168, available_seats: 507, expiry_date: '2029-09-26', device_usage: null },
      charts: {},
    },
    { key: 'teamviewer', label: 'TeamViewer', description: 'Remote access', status: 'Error', error: 'token expired', connected: false },
    { key: 'synthesia', label: 'Synthesia', description: 'AI video', status: 'Not set up', connected: false },
    {
      key: 'google_workspace', label: 'Google Workspace', description: 'Users, devices and Drive sharing', status: null, connected: true,
      metrics: { users: 46, active_users: 45, suspended: 1, archived: 0, admins: 5, two_sv_enrolled: 27, never_signed_in: 2, groups: 2, devices: 178, domains: 2 },
      charts: { two_sv: [{ name: 'Enrolled in 2-step verification', count: 27 }, { name: 'Not enrolled', count: 18 }] },
      sharing: null,
    },
    {
      key: 'warranty', label: 'Dell / Lenovo Warranty', description: 'Manufacturer support', status: null, connected: true,
      metrics: { assets_checked: 3, active: 2, expiring_90d: 1, expired: 1 },
      charts: {},
      expiring: [{ asset_id: 'LT1', asset_pk: 7, product: 'Latitude 3540', end_date: '2027-01-01', days_left: 20 }],
    },
  ],
};

test('shows every app with its headline, status and details', async () => {
  api.get.mockResolvedValue({ data: overview });
  render(<IntegrationsDashboard />);

  expect(await screen.findByText('93 of 100 seats in use')).toBeInTheDocument();
  expect(screen.getByText('500+')).toBeInTheDocument();
  expect(screen.getByText('Could not read TeamViewer: token expired')).toBeInTheDocument();
  expect(screen.getByText(/Synthesia is not set up/)).toBeInTheDocument();
  expect(within(screen.getByRole('table')).getByText('LT1')).toBeInTheDocument();
  expect(screen.getByText('60%')).toBeInTheDocument();
  expect(screen.getByText('18 active users not enrolled')).toBeInTheDocument();
  expect(screen.getByText(/No Drive sharing scan has finished yet/)).toBeInTheDocument();
  expect(api.get).toHaveBeenCalledWith('/integrations/overview/');
});
