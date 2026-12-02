import React, { useCallback, useEffect, useState } from 'react';
import { useApp } from '../context/AppContext';
import { useAuth } from '../context/AuthContext';
import { Modal } from '../components/common/Modal';
import { ConfirmModal } from '../components/common/ConfirmModal';
import { Badge } from '../components/common/Badge';
import { EmptyState } from '../components/common/EmptyState';
import { userService, invitationService } from '../services/api';
import {
  Users,
  UserPlus,
  Mail,
  Phone,
  ShieldCheck,
  RefreshCw,
  XCircle,
  Send,
  UserCog
} from 'lucide-react';

const INVITABLE_ROLES = ['Staff', 'Manager'];

const getErrorDetail = (err, fallback) =>
  err?.response?.data?.detail || err?.message || fallback;

export const UserManagement = () => {
  const { addToast } = useApp();
  const { user: currentUser } = useAuth();

  // Managers can manage invitations, while member role/status changes remain
  // restricted to Admins and are enforced by the backend.
  const isAdmin = currentUser?.role === 'Admin';
  const canManageInvitations = isAdmin || currentUser?.role === 'Manager';

  const [users, setUsers] = useState([]);
  const [invitations, setInvitations] = useState([]);
  const [loading, setLoading] = useState(true);
  const [isInviteOpen, setIsInviteOpen] = useState(false);
  const [inviteForm, setInviteForm] = useState({ email: '', role: 'Staff' });
  const [inviteError, setInviteError] = useState('');
  const [savingInvite, setSavingInvite] = useState(false);
  const [selectedInvitation, setSelectedInvitation] = useState(null);
  const [isRevokeOpen, setIsRevokeOpen] = useState(false);

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const [usersResponse, invitationsResponse] = await Promise.all([
        userService.getAll(),
        canManageInvitations ? invitationService.getAll() : Promise.resolve({ data: [] })
      ]);
      setUsers(usersResponse.data);
      setInvitations(invitationsResponse.data);
    } catch (err) {
      addToast(getErrorDetail(err, 'Unable to load team data.'), 'error');
    } finally {
      setLoading(false);
    }
  }, [addToast, canManageInvitations]);

  useEffect(() => {
    loadData();
  }, [loadData]);

  const handleInvite = async (e) => {
    e.preventDefault();
    setInviteError('');

    if (!inviteForm.email.trim() || !inviteForm.email.includes('@')) {
      setInviteError('Please enter a valid email address.');
      return;
    }

    setSavingInvite(true);
    try {
      await invitationService.create(inviteForm.email.trim(), inviteForm.role);
      addToast(`Invitation sent to ${inviteForm.email.trim()}.`, 'success');
      setIsInviteOpen(false);
      setInviteForm({ email: '', role: 'Staff' });
      await loadData();
    } catch (err) {
      const detail = getErrorDetail(err, 'Failed to send invitation.');
      setInviteError(detail);
    } finally {
      setSavingInvite(false);
    }
  };

  const handleRoleChange = async (member, role) => {
    if (role === member.role) return;
    try {
      await userService.updateRole(member.id, role);
      addToast(`${member.fullName || member.email} is now ${role}.`, 'success');
      await loadData();
    } catch (err) {
      addToast(getErrorDetail(err, 'Failed to update role.'), 'error');
    }
  };

  const handleStatusToggle = async (member) => {
    try {
      await userService.updateStatus(member.id, !member.isActive);
      addToast(
        `${member.fullName || member.email} was ${member.isActive ? 'deactivated' : 'activated'}.`,
        'info'
      );
      await loadData();
    } catch (err) {
      addToast(getErrorDetail(err, 'Failed to update status.'), 'error');
    }
  };

  const handleResend = async (invitation) => {
    try {
      await invitationService.resend(invitation.id);
      addToast(`Invitation re-sent to ${invitation.email}.`, 'success');
      await loadData();
    } catch (err) {
      addToast(getErrorDetail(err, 'Failed to resend invitation.'), 'error');
    }
  };

  const handleRevoke = async () => {
    if (!selectedInvitation) return;
    try {
      await invitationService.revoke(selectedInvitation.id);
      addToast(`Invitation to ${selectedInvitation.email} revoked.`, 'info');
      setIsRevokeOpen(false);
      await loadData();
    } catch (err) {
      addToast(getErrorDetail(err, 'Failed to revoke invitation.'), 'error');
    }
  };

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <h2 className="text-xl font-bold text-slate-900 dark:text-white">User Management</h2>
          <p className="text-xs text-slate-500 dark:text-slate-400">
            Manage your business team, roles and staff invitations ({users.length} members)
          </p>
        </div>

        {canManageInvitations && (
          <button
            onClick={() => {
              setInviteForm({ email: '', role: 'Staff' });
              setInviteError('');
              setIsInviteOpen(true);
            }}
            className="flex items-center gap-2 px-4 py-2.5 bg-blue-600 hover:bg-blue-700 text-white rounded-xl text-xs font-bold shadow-md shadow-blue-500/20 transition-all self-start sm:self-auto"
          >
            <UserPlus className="w-4 h-4" />
            Invite Team Member
          </button>
        )}
      </div>

      {/* Team Members */}
      <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl shadow-soft overflow-hidden">
        <div className="flex items-center gap-2 px-5 py-4 border-b border-slate-100 dark:border-slate-800">
          <Users className="w-4 h-4 text-blue-500" />
          <h3 className="text-sm font-bold text-slate-800 dark:text-slate-200">Team Members</h3>
        </div>

        {loading ? (
          <p className="text-xs text-slate-400 p-6 text-center">Loading team members...</p>
        ) : users.length === 0 ? (
          <EmptyState
            title="No team members yet"
            description="Invite your first Staff or Manager to collaborate."
          />
        ) : (
          <div className="divide-y divide-slate-100 dark:divide-slate-800">
            {users.map((member) => {
              const isSelf = member.id === currentUser?.id;

              return (
                <div
                  key={member.id}
                  className="p-5 flex flex-col lg:flex-row lg:items-center gap-4"
                >
                  <div className="flex items-center gap-3 flex-1 min-w-0">
                    <div className="w-10 h-10 rounded-xl bg-blue-50 dark:bg-blue-950/60 text-blue-600 dark:text-blue-400 flex items-center justify-center font-bold text-sm shrink-0 uppercase">
                      {(member.fullName || member.email || '?').charAt(0)}
                    </div>
                    <div className="min-w-0">
                      <div className="flex items-center gap-2">
                        <span className="font-semibold text-sm text-slate-900 dark:text-white truncate">
                          {member.fullName || 'Unnamed'}
                        </span>
                        {isSelf && (
                          <span className="text-[10px] font-bold text-blue-600 dark:text-blue-400">(You)</span>
                        )}
                      </div>
                      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[11px] text-slate-500 dark:text-slate-400 mt-0.5">
                        <span className="flex items-center gap-1">
                          <Mail className="w-3 h-3" /> {member.email}
                        </span>
                        {member.phone && (
                          <span className="flex items-center gap-1">
                            <Phone className="w-3 h-3" /> {member.phone}
                          </span>
                        )}
                      </div>
                    </div>
                  </div>

                  <div className="flex flex-wrap items-center gap-3 lg:justify-end">
                    <Badge variant={member.emailVerified ? 'success' : 'warning'}>
                      {member.emailVerified ? 'Verified' : 'Unverified'}
                    </Badge>

                    <Badge variant={member.isActive ? 'success' : 'danger'}>
                      {member.isActive ? 'Active' : 'Inactive'}
                    </Badge>

                    {member.role === 'Admin' ? (
                      <span className="flex items-center gap-1 text-xs font-bold text-purple-600 dark:text-purple-400 px-2.5 py-1">
                        <ShieldCheck className="w-3.5 h-3.5" /> Admin
                      </span>
                    ) : isAdmin ? (
                      <div className="flex items-center gap-1.5">
                        <UserCog className="w-3.5 h-3.5 text-slate-400" />
                        <select
                          value={member.role}
                          onChange={(e) => handleRoleChange(member, e.target.value)}
                          disabled={isSelf}
                          className="px-2.5 py-1.5 text-xs bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 rounded-lg focus:outline-none focus:border-blue-500 disabled:opacity-60"
                        >
                          {INVITABLE_ROLES.map((role) => (
                            <option key={role} value={role}>{role}</option>
                          ))}
                        </select>
                      </div>
                    ) : (
                      <span className="flex items-center gap-1 text-xs font-bold text-slate-600 dark:text-slate-300 px-2.5 py-1">
                        <UserCog className="w-3.5 h-3.5" /> {member.role}
                      </span>
                    )}

                    {isAdmin && !isSelf && (
                      <button
                        onClick={() => handleStatusToggle(member)}
                        className={`px-3 py-1.5 text-xs font-semibold rounded-lg transition-colors ${
                          member.isActive
                            ? 'text-rose-600 bg-rose-50 dark:bg-rose-950/50 hover:bg-rose-100'
                            : 'text-emerald-600 bg-emerald-50 dark:bg-emerald-950/50 hover:bg-emerald-100'
                        }`}
                      >
                        {member.isActive ? 'Deactivate' : 'Activate'}
                      </button>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* Invitation management is available to Admins and Managers. */}
      {canManageInvitations && (
      <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl shadow-soft overflow-hidden">
        <div className="flex items-center gap-2 px-5 py-4 border-b border-slate-100 dark:border-slate-800">
          <Send className="w-4 h-4 text-emerald-500" />
          <h3 className="text-sm font-bold text-slate-800 dark:text-slate-200">Invitations</h3>
        </div>

        {loading ? (
          <p className="text-xs text-slate-400 p-6 text-center">Loading invitations...</p>
        ) : invitations.length === 0 ? (
          <p className="text-xs text-slate-400 p-6 text-center">No invitations have been sent yet.</p>
        ) : (
          <div className="divide-y divide-slate-100 dark:divide-slate-800">
            {invitations.map((invitation) => (
              <div
                key={invitation.id}
                className="p-5 flex flex-col lg:flex-row lg:items-center gap-4"
              >
                <div className="flex-1 min-w-0">
                  <div className="flex items-center gap-2">
                    <Mail className="w-3.5 h-3.5 text-slate-400" />
                    <span className="font-semibold text-sm text-slate-900 dark:text-white truncate">
                      {invitation.email}
                    </span>
                    <Badge variant="primary">{invitation.role}</Badge>
                  </div>
                  <span className="text-[11px] text-slate-400 mt-0.5 block">
                    Invited by {invitation.invitedBy || 'Admin'}
                  </span>
                </div>

                <div className="flex flex-wrap items-center gap-3 lg:justify-end">
                  <Badge
                    variant={
                      invitation.status === 'accepted'
                        ? 'success'
                        : invitation.status === 'revoked'
                          ? 'danger'
                          : 'warning'
                    }
                  >
                    {invitation.status}
                  </Badge>

                  {invitation.status === 'pending' && (
                    <>
                      <button
                        onClick={() => handleResend(invitation)}
                        className="flex items-center gap-1 px-3 py-1.5 text-xs font-semibold text-blue-600 bg-blue-50 dark:bg-blue-950/50 hover:bg-blue-100 rounded-lg transition-colors"
                      >
                        <RefreshCw className="w-3.5 h-3.5" /> Resend
                      </button>
                      <button
                        onClick={() => {
                          setSelectedInvitation(invitation);
                          setIsRevokeOpen(true);
                        }}
                        className="flex items-center gap-1 px-3 py-1.5 text-xs font-semibold text-rose-600 bg-rose-50 dark:bg-rose-950/50 hover:bg-rose-100 rounded-lg transition-colors"
                      >
                        <XCircle className="w-3.5 h-3.5" /> Revoke
                      </button>
                    </>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
      )}

      {/* Invite Modal */}
      <Modal
        isOpen={isInviteOpen}
        onClose={() => setIsInviteOpen(false)}
        title="Invite a Team Member"
        subtitle="Send a secure, single-use invitation to join your business"
        maxWidth="max-w-lg"
      >
        <form onSubmit={handleInvite} className="space-y-4">
          <div>
            <label className="block text-xs font-bold text-slate-700 dark:text-slate-300 mb-1">
              Employee Email *
            </label>
            <input
              type="email"
              value={inviteForm.email}
              onChange={(e) => {
                setInviteForm({ ...inviteForm, email: e.target.value });
                setInviteError('');
              }}
              placeholder="e.g. amit@example.com"
              className={`w-full px-3 py-2 text-xs bg-slate-50 dark:bg-slate-800 border rounded-xl focus:outline-none ${
                inviteError ? 'border-rose-500' : 'border-slate-200 dark:border-slate-700 focus:border-blue-500'
              }`}
            />
          </div>

          <div>
            <label className="block text-xs font-bold text-slate-700 dark:text-slate-300 mb-1">
              Role *
            </label>
            <select
              value={inviteForm.role}
              onChange={(e) => setInviteForm({ ...inviteForm, role: e.target.value })}
              className="w-full px-3 py-2 text-xs bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 rounded-xl focus:outline-none focus:border-blue-500"
            >
              {INVITABLE_ROLES.map((role) => (
                <option key={role} value={role}>{role}</option>
              ))}
            </select>
            <p className="text-[10px] text-slate-400 mt-1">
              Admins are never created through invitations.
            </p>
          </div>

          {inviteError && (
            <p className="text-[11px] text-rose-500" role="alert">{inviteError}</p>
          )}

          <div className="flex items-center justify-end gap-2 pt-3 border-t border-slate-100 dark:border-slate-800">
            <button
              type="button"
              onClick={() => setIsInviteOpen(false)}
              className="px-4 py-2 text-xs text-slate-600 hover:bg-slate-100 rounded-xl"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={savingInvite}
              className="px-5 py-2 text-xs font-bold text-white bg-blue-600 hover:bg-blue-700 disabled:opacity-60 rounded-xl shadow-md transition-colors"
            >
              {savingInvite ? 'Sending...' : 'Send Invitation'}
            </button>
          </div>
        </form>
      </Modal>

      {/* Revoke Confirmation */}
      <ConfirmModal
        isOpen={isRevokeOpen}
        onClose={() => setIsRevokeOpen(false)}
        onConfirm={handleRevoke}
        title="Revoke Invitation"
        message={`Revoke the pending invitation for "${selectedInvitation?.email}"? The invitation link will stop working immediately.`}
        confirmText="Revoke Invitation"
      />
    </div>
  );
};
