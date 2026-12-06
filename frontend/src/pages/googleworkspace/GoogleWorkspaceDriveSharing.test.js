import React from 'react';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
// react-router v7 ships ESM-only exports that this Jest setup can't resolve.
jest.mock('react-router-dom', () => ({ useNavigate: () => jest.fn() }), { virtual: true });
import { TextDecoder, TextEncoder } from 'util';
import api from '../../api/axios';

// The data grid needs these, and this Jest environment (jsdom) lacks them; set before loading the page.
Object.assign(global, { TextEncoder, TextDecoder });
const { default: GoogleWorkspaceDriveSharing, sharedWithLabel } = require('./GoogleWorkspaceDriveSharing');

jest.mock('../../api/axios', () => ({ __esModule: true, default: { get: jest.fn(), post: jest.fn() } }));

const scan = {
  id: 1, status: 'completed', started_at: '2026-12-01T10:00:00Z', finished_at: '2026-12-01T10:05:00Z',
  users_total: 2, users_scanned: 2, shared_drives_scanned: 1, shares_found: 2, errors: [], message: '',
};
const share = (overrides) => ({
  id: 1, file_id: 'f1', file_name: 'Budget', mime_type: 'application/vnd.google-apps.spreadsheet',
  web_view_link: 'https://docs.google.com/x', modified_at: null, owner_email: 'asha@ndtatlas.com',
  shared_drive_name: '', is_shared_drive_member: false, permission_type: 'user', role: 'writer',
  email: 'x@gmail.com', domain: 'gmail.com', display_name: 'X', audience: 'external', discoverable: false,
  inherited: false, revoked_at: null, ...overrides,
});

const mockApi = (canRevoke) => {
  api.get.mockImplementation((url) => {
    if (url.endsWith('/status/')) {
      return Promise.resolve({ data: {
        running: null, latest: scan, latest_completed: scan, can_revoke: canRevoke,
        required_scope: 'https://www.googleapis.com/auth/drive', client_ids: ['123'],
      } });
    }
    return Promise.resolve({ data: {
      scan,
      summary: { total: 2, external: 1, anyone: 1, internal: 0, files: 1, external_files: 1 },
      shares: [share(), share({ id: 2, permission_type: 'anyone', email: '', audience: 'anyone', role: 'reader' })],
      total: 2,
      truncated: false,
    } });
  });
};

const renderPage = () => render(<GoogleWorkspaceDriveSharing />);

afterEach(() => jest.clearAllMocks());

test('labels who an item is shared with', () => {
  expect(sharedWithLabel(share({ permission_type: 'anyone', discoverable: true }))).toBe('Public on the web');
  expect(sharedWithLabel(share({ permission_type: 'domain', domain: 'partner.com' }))).toBe('Everyone at partner.com');
  expect(sharedWithLabel(share())).toBe('x@gmail.com');
});

test('super admin removes one entry after confirming', async () => {
  mockApi(true);
  api.post.mockResolvedValue({ data: { results: [{ id: 1, ok: true, message: 'Removed.' }], removed: 1, failed: 0 } });
  renderPage();

  expect(await screen.findByText('x@gmail.com')).toBeInTheDocument();
  expect(screen.getByText('Anyone with the link')).toBeInTheDocument();
  await userEvent.click(screen.getAllByRole('button', { name: 'Remove' })[0]);
  const dialog = await screen.findByRole('dialog');
  expect(within(dialog).getByText(/Budget/)).toBeInTheDocument();
  await userEvent.click(within(dialog).getByRole('button', { name: 'Remove access' }));

  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/integrations/google-drive-sharing/revoke/', { share_ids: [1] }));
  expect(await screen.findByText('Removed 1 of 1 sharing entry.')).toBeInTheDocument();
});

test('IT specialists see the list without remove buttons', async () => {
  mockApi(false);
  renderPage();
  expect(await screen.findByText('x@gmail.com')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Remove' })).not.toBeInTheDocument();
  expect(screen.getByText(/Only super admins can remove access/)).toBeInTheDocument();
});
