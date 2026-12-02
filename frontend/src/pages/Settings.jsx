import React, { useState, useEffect, useRef } from 'react';
import { useNavigate } from 'react-router-dom';
import { useApp } from '../context/AppContext';
import { useAuth } from '../context/AuthContext';
import { userService, uploadService, authService, ownershipService } from '../services/api';
import { authStorage } from '../services/authStorage';
import { Modal } from '../components/common/Modal';
import { ImageCropModal } from '../components/common/ImageCropModal';
import { TimezoneSelect } from '../components/common/TimezoneSelect';
import { resolveAssetUrl, IMAGE_ACCEPT, IMAGE_MAX_BYTES } from '../utils/media';
import { validatePasswordPolicy } from '../utils/passwordPolicy';
import { getFriendlyErrorMessage } from '../utils/errorMessages';
import {
  buildStoreSettingsPayload,
  canEditStoreTimezone,
  ensureTimezoneOption,
  getIanaTimezones,
  isValidIanaTimezone,
  resolveStoreSaveError
} from '../utils/timezones';
import {
  WEEK_START_OPTIONS,
  canEditStoreWeekStart,
  parseStoreWeekStart
} from '../utils/weekStarts';
import {
  Store,
  User,
  Shield,
  Palette,
  Users,
  RefreshCw,
  Save,
  Sun,
  Moon,
  ChevronRight,
  Database,
  Lock,
  AlertTriangle,
  Upload,
  ExternalLink,
  Trash2,
  MailCheck,
  Crown,
  ArrowRightLeft,
  ShieldCheck,
  Eye,
  EyeOff
} from 'lucide-react';

const TAB_LIST = [
  { id: 'store', label: 'Store Config', icon: Store },
  { id: 'profile', label: 'My Profile', icon: User },
  { id: 'users', label: 'Team Members', icon: Users },
  { id: 'preferences', label: 'Preferences', icon: Palette },
  { id: 'data', label: 'Data Management', icon: Database }
];

// Which Settings sections each role may open. Enforced here for the UI and
// independently on the backend APIs (defence in depth).
//  - Admin:   every section (unchanged).
//  - Manager: My Profile, Team Members, Preferences (no Store Config,
//             no Data Management, no Monthly Revenue Target).
//  - Staff:   My Profile only.
const ROLE_TABS = {
  Admin: ['store', 'profile', 'users', 'preferences', 'data'],
  Manager: ['profile', 'users', 'preferences'],
  Staff: ['profile']
};

const buildProfileForm = (user) => ({
  fullName: user?.fullName || '',
  email: user?.email || '',
  phone: user?.phone || '',
  jobDesignation: user?.jobDesignation || '',
  department: user?.department || '',
  avatarUrl: user?.avatarUrl || ''
});

export const Settings = () => {
  const {
    settings,
    updateSettings,
    updateStoreProfile,
    toggleTheme,
    theme,
    currentRole,
    addToast,
    monthlyTargets,
    updateMonthlyTarget
  } = useApp();

  const { user, updateProfile, logout, changePassword, clearSession } = useAuth();
  const navigate = useNavigate();

  const [activeTab, setActiveTab] = useState('profile');
  const [isSaving, setIsSaving] = useState(false);
  const [isUploadingAvatar, setIsUploadingAvatar] = useState(false);
  const [isUploadingLogo, setIsUploadingLogo] = useState(false);
  const storeLogoInputRef = useRef(null);

  // ─── Account deletion (email-verified, single-use) ───────────────────
  const [isDeleteOpen, setIsDeleteOpen] = useState(false);
  const [deleteStep, setDeleteStep] = useState('confirm');
  const [deleteToken, setDeleteToken] = useState('');
  const [deleteError, setDeleteError] = useState('');
  const [isDeleting, setIsDeleting] = useState(false);

  // ─── Ownership transfer (Owner only, 2-step verified handshake) ──────
  const [isTransferOpen, setIsTransferOpen] = useState(false);
  const [transferStep, setTransferStep] = useState('recipient');
  const [transferForm, setTransferForm] = useState({ recipientEmail: '', password: '' });
  const [transferOtp, setTransferOtp] = useState('');
  const [transferId, setTransferId] = useState('');
  const [transferRecipient, setTransferRecipient] = useState('');
  const [transferError, setTransferError] = useState('');
  const [isTransferring, setIsTransferring] = useState(false);

  // ─── Change password (authenticated, current-session revoking) ───────
  const [isChangePasswordOpen, setIsChangePasswordOpen] = useState(false);
  // Enter in the first two fields advances focus instead of submitting.
  const newPasswordInputRef = useRef(null);
  const confirmPasswordInputRef = useRef(null);
  const [changePasswordForm, setChangePasswordForm] = useState({
    currentPassword: '',
    newPassword: '',
    confirmPassword: ''
  });
  const [showCurrentPassword, setShowCurrentPassword] = useState(false);
  const [showNewPassword, setShowNewPassword] = useState(false);
  const [showConfirmPassword, setShowConfirmPassword] = useState(false);
  const [changePasswordError, setChangePasswordError] = useState('');
  const [isChangingPassword, setIsChangingPassword] = useState(false);
  // Inline (non-toast) 15-day change-limit message shown in the profile tab.
  const [changePasswordRestriction, setChangePasswordRestriction] = useState('');

  // ─── Local form states ───────────────────────────────────────────────
  const [storeForm, setStoreForm] = useState({ ...settings.store });
  const [profileForm, setProfileForm] = useState(() => buildProfileForm(user));
  const [prefsForm, setPrefsForm] = useState({ ...settings.preferences });

  // Business timezone: the complete IANA list is resolved once per session.
  const [timezoneOptions] = useState(() => getIanaTimezones());
  const [timezoneError, setTimezoneError] = useState('');

  // Team members (real, business-scoped backend members)
  const [teamMembers, setTeamMembers] = useState([]);
  const [teamLoading, setTeamLoading] = useState(false);

  const isAdmin = currentRole === 'Admin';

  // Only an Admin may change the business timezone (backend-enforced too).
  const canEditTimeZone = canEditStoreTimezone(currentRole);

  // Only an Admin may change the reporting week start; Managers and Staff
  // inherit the business value (backend-enforced too).
  const canEditWeekStart = canEditStoreWeekStart(currentRole);

  // The saved week start, showing the Monday default when the backend has
  // not configured one yet.
  const weekStartValue = parseStoreWeekStart(storeForm);

  // The saved zone is always selectable, even if the runtime names it with a
  // legacy alias — the business timezone is never dropped from the list.
  const timezoneChoices = ensureTimezoneOption(timezoneOptions, storeForm.timezone);

  // Role-scoped Settings sections. A user can never render a section their
  // role is not allowed to open, even by editing frontend state.
  const allowedTabs = ROLE_TABS[currentRole] || ['profile'];
  const visibleTabs = TAB_LIST.filter((tab) => allowedTabs.includes(tab.id));
  const canViewTeam = ['Admin', 'Manager'].includes(currentRole);

  // If the active tab is not permitted for the current role, fall back to
  // the first allowed section.
  useEffect(() => {
    if (!allowedTabs.includes(activeTab)) {
      setActiveTab(allowedTabs[0]);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [currentRole, activeTab]);

  // Keep the store form in sync once the backend profile has loaded.
  useEffect(() => {
    setStoreForm(prev => ({ ...prev, ...settings.store }));
  }, [settings.store]);

  // Keep the profile form in sync with the authenticated user.
  useEffect(() => {
    setProfileForm(buildProfileForm(user));
  }, [user]);

  // Load real team members for the active business (Admin and Manager).
  useEffect(() => {
    if (!canViewTeam) return undefined;

    let isActive = true;
    setTeamLoading(true);

    userService
      .getAll()
      .then((response) => {
        if (isActive) setTeamMembers(response.data);
      })
      .catch((err) => {
        if (isActive) {
          addToast(
            err.response?.data?.detail || 'Unable to load team members.',
            'error'
          );
        }
      })
      .finally(() => {
        if (isActive) setTeamLoading(false);
      });

    return () => {
      isActive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [canViewTeam]);

  // Monthly Revenue Target
  const [targetMonth, setTargetMonth] = useState(() => {
    const today = new Date();
    return `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, '0')}`;
  });

  const [targetDraft, setTargetDraft] = useState(null);
  const [isSavingTarget, setIsSavingTarget] = useState(false);

  // ─── Handlers ──────────────────────────────────────────────────────
  const handleSaveStore = async () => {
    const requestedTimezone = typeof storeForm.timezone === 'string'
      ? storeForm.timezone.trim()
      : '';

    // Guard against a non-IANA value before sending anything.
    if (requestedTimezone && !isValidIanaTimezone(requestedTimezone)) {
      setTimezoneError('Please choose a valid IANA time zone from the list.');
      return;
    }

    setTimezoneError('');
    setIsSaving(true);

    try {
      // Preserves every existing field; includes the timezone only when a
      // valid zone is selected, so it is never reset while saving.
      const payload = buildStoreSettingsPayload(storeForm);

      await updateStoreProfile(payload);
    } catch (error) {
      // AppContext already shows a toast; surface timezone-specific errors
      // inline next to the field as well.
      const message = resolveStoreSaveError(error, '');

      if (/time ?zone/i.test(message)) {
        setTimezoneError(message);
      }
    } finally {
      setIsSaving(false);
    }
  };

  const handleStoreLogoSelect = async (event) => {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (!file) return;

    if (!IMAGE_ACCEPT.split(',').includes(file.type)) {
      addToast('Choose a JPG, PNG, WEBP or GIF logo image.', 'error');
      return;
    }

    if (file.size > IMAGE_MAX_BYTES) {
      addToast('Business logo must be 3 MB or smaller.', 'error');
      return;
    }

    setIsUploadingLogo(true);
    try {
      const response = await uploadService.image(file);
      setStoreForm(prev => ({ ...prev, logoUrl: response.data.url }));
      addToast('Logo uploaded. Save Store Configuration to apply it to invoices.', 'success');
    } catch (error) {
      addToast(
        error.response?.data?.detail || error.message || 'Logo upload failed. Please try again.',
        'error'
      );
    } finally {
      setIsUploadingLogo(false);
    }
  };

  const handleSaveProfile = async () => {
    setIsSaving(true);

    try {
      const payload = {
        fullName: profileForm.fullName ?? '',
        jobDesignation: profileForm.jobDesignation ?? '',
        department: profileForm.department ?? '',
        avatarUrl: profileForm.avatarUrl ?? ''
      };

      if (profileForm.phone && profileForm.phone.trim()) {
        payload.phone = profileForm.phone.trim();
      }

      await updateProfile(payload);
      addToast('Profile updated successfully.', 'success');
    } catch (err) {
      addToast(
        err.response?.data?.detail ||
        err.message ||
        'Failed to update profile.',
        'error'
      );
    } finally {
      setIsSaving(false);
    }
  };

  const openChangePassword = async () => {
    // Ask the backend whether the rolling 15-day cap is already reached before
    // showing the form, so a restricted user is told immediately instead of
    // after typing every password. The backend still enforces the cap on submit.
    try {
      const response = await authService.getPasswordChangeStatus();

      if (response.data?.restricted) {
        // Show the restriction inline (never a toast) and keep it visible while
        // the account stays restricted; the form must not open.
        setChangePasswordRestriction(
          response.data.message ||
            'You can change your password a maximum of 3 times within 15 days.'
        );
        return;
      }
    } catch {
      // A failed pre-check must never block a legitimate change; fall through
      // and let the backend decide.
    }

    // Eligible again (or the check could not run): clear the inline restriction
    // and open the normal form.
    setChangePasswordRestriction('');
    setChangePasswordForm({ currentPassword: '', newPassword: '', confirmPassword: '' });
    setShowCurrentPassword(false);
    setShowNewPassword(false);
    setShowConfirmPassword(false);
    setChangePasswordError('');
    setIsChangePasswordOpen(true);
  };

  const handleChangePassword = async () => {
    // Ignore a second submit (double Enter, or Enter while a request is already
    // in flight) so a change can never be sent twice.
    if (isChangingPassword) return;

    setChangePasswordError('');

    const { currentPassword, newPassword, confirmPassword } = changePasswordForm;

    if (!currentPassword) {
      setChangePasswordError('Please enter your current password.');
      return;
    }

    const policyError = validatePasswordPolicy(newPassword);

    if (policyError) {
      setChangePasswordError(policyError);
      return;
    }

    if (newPassword !== confirmPassword) {
      setChangePasswordError('Passwords do not match.');
      return;
    }

    if (newPassword === currentPassword) {
      setChangePasswordError('Your new password must be different from your current password.');
      return;
    }

    setIsChangingPassword(true);

    try {
      await changePassword({ currentPassword, newPassword, confirmPassword });
      setIsChangePasswordOpen(false);
      // Every session (including this one) is revoked server-side, so drop the
      // local session and require a fresh login with the new password.
      clearSession();
      // Stash the success banner in sessionStorage (not router state) so it is
      // guaranteed to survive the session clear and the redirect to /login,
      // where a redirect-guard could otherwise overwrite the router state.
      authStorage.setSuccessNotice(
        'Password changed successfully. Please log in again with your new password.'
      );
      navigate('/login', { replace: true, state: { passwordChanged: true } });
    } catch (err) {
      setChangePasswordError(
        getFriendlyErrorMessage(err, 'Unable to change your password. Please try again.')
      );
    } finally {
      setIsChangingPassword(false);
    }
  };

  const [avatarCropFile, setAvatarCropFile] = useState(null);

  const handleAvatarUpload = (event) => {
    const file = event.target.files?.[0];
    event.target.value = '';

    if (!file) return;

    if (!IMAGE_ACCEPT.split(',').includes(file.type)) {
      addToast('Please choose a JPG, PNG, WEBP or GIF image.', 'error');
      return;
    }

    if (file.size > IMAGE_MAX_BYTES) {
      addToast('Profile picture must be 3 MB or smaller.', 'error');
      return;
    }

    setAvatarCropFile(file);
  };

  const handleCroppedAvatarUpload = async (croppedFile) => {
    setAvatarCropFile(null);
    setIsUploadingAvatar(true);

    try {
      const response = await uploadService.image(croppedFile);
      setProfileForm(prev => ({ ...prev, avatarUrl: response.data.url }));
      addToast('Picture cropped and uploaded. Click "Update Profile" to save.', 'success');
    } catch (err) {
      addToast(
        err.response?.data?.detail || err.message || 'Image upload failed. Please try again.',
        'error'
      );
    } finally {
      setIsUploadingAvatar(false);
    }
  };

  const handleSavePrefs = async () => {
    setIsSaving(true);
    await updateSettings({ ...settings, preferences: prefsForm });
    setIsSaving(false);
  };

  const handleSaveMonthlyTarget = async () => {
    if (targetDraft === null && monthlyTargets[targetMonth] === undefined) {
      addToast('Please enter a monthly revenue target.', 'error');
      return;
    }

    const targetValue = Number(
      targetDraft !== null
        ? targetDraft
        : monthlyTargets[targetMonth]
    );

    if (!Number.isFinite(targetValue) || targetValue < 0) {
      addToast('Please enter a valid target amount.', 'error');
      return;
    }

    setIsSavingTarget(true);

    try {
      await updateMonthlyTarget(targetMonth, targetValue);
      setTargetDraft(null);
    } catch (error) {
      // Error toast is already handled by AppContext.
    } finally {
      setIsSavingTarget(false);
    }
  };

  // ─── Account deletion workflow ──────────────────────────────────────
  const isBusinessClosure = currentRole === 'Admin';

  const openDeleteModal = () => {
    setDeleteStep('confirm');
    setDeleteToken('');
    setDeleteError('');
    setIsDeleteOpen(true);
  };

  const handleRequestDeletionCode = async () => {
    setDeleteError('');
    setIsDeleting(true);

    try {
      await authService.requestAccountDeletion();
      setDeleteStep('verify');
      addToast('A verification code has been sent to your email.', 'success');
    } catch (err) {
      const detail = err.response?.data?.detail;
      setDeleteError(
        typeof detail === 'string'
          ? detail
          : detail?.message || err.message || 'Unable to send the verification code.'
      );
    } finally {
      setIsDeleting(false);
    }
  };

  const handleConfirmDeletion = async () => {
    if (!deleteToken.trim()) {
      setDeleteError('Please enter the verification code from your email.');
      return;
    }

    setDeleteError('');
    setIsDeleting(true);

    try {
      const response = await authService.confirmAccountDeletion(deleteToken.trim());
      setIsDeleteOpen(false);
      addToast(response.data?.message || 'Your account has been updated.', 'success');
      logout();
      navigate('/login', { replace: true });
    } catch (err) {
      const detail = err.response?.data?.detail;
      setDeleteError(
        typeof detail === 'string'
          ? detail
          : detail?.message || err.message || 'Invalid or expired verification code.'
      );
    } finally {
      setIsDeleting(false);
    }
  };

  // ─── Ownership transfer workflow ────────────────────────────────────
  const openTransferModal = () => {
    setTransferStep('recipient');
    setTransferForm({ recipientEmail: '', password: '' });
    setTransferOtp('');
    setTransferId('');
    setTransferRecipient('');
    setTransferError('');
    setIsTransferOpen(true);
  };

  const handleInitiateTransfer = async () => {
    const recipientEmail = transferForm.recipientEmail.trim();

    if (!recipientEmail || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(recipientEmail)) {
      setTransferError('Enter a valid recipient email address.');
      return;
    }

    if (!transferForm.password) {
      setTransferError('Enter your current password to confirm your identity.');
      return;
    }

    setTransferError('');
    setIsTransferring(true);

    try {
      const response = await ownershipService.initiateTransfer({
        recipientEmail,
        password: transferForm.password
      });

      setTransferId(response.data.transferId);
      setTransferRecipient(response.data.recipientEmail || recipientEmail);
      setTransferForm(prev => ({ ...prev, password: '' }));
      setTransferStep('otp');
      addToast('A verification code has been sent to your email.', 'success');
    } catch (err) {
      setTransferError(
        err.response?.data?.detail ||
        err.message ||
        'Unable to start the ownership transfer.'
      );
    } finally {
      setIsTransferring(false);
    }
  };

  const handleVerifyTransfer = async () => {
    const otp = transferOtp.trim();

    if (!/^\d{6}$/.test(otp)) {
      setTransferError('Enter the 6-digit verification code from your email.');
      return;
    }

    setTransferError('');
    setIsTransferring(true);

    try {
      await ownershipService.verifyTransfer({ transferId, otp });
      setTransferStep('done');
      addToast('Ownership transfer invitation sent to the recipient.', 'success');
    } catch (err) {
      setTransferError(
        err.response?.data?.detail ||
        err.message ||
        'Invalid or expired verification code.'
      );
    } finally {
      setIsTransferring(false);
    }
  };

  return (
    <div className="space-y-6">
      {/* Header */}
      <div>
        <h2 className="text-xl font-bold text-slate-900 dark:text-white">System Preferences & Configuration</h2>
        <p className="text-xs text-slate-500 dark:text-slate-400">
          Manage your store details, user accounts, billing preferences and application behavior
        </p>
      </div>

      <div className="flex flex-col lg:flex-row gap-6">
        {/* Sidebar Tab Navigation */}
        <div className="lg:w-56 shrink-0">
          <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl p-2 shadow-soft space-y-1">
            {visibleTabs.map((tab) => (
              <button
                key={tab.id}
                onClick={() => setActiveTab(tab.id)}
                className={`w-full flex items-center gap-2.5 px-3 py-2.5 rounded-xl text-xs font-semibold transition-all ${activeTab === tab.id
                  ? 'bg-blue-600 text-white shadow-sm'
                  : 'text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800'
                  }`}
              >
                <tab.icon className="w-4 h-4 shrink-0" />
                <span className="flex-1 text-left">{tab.label}</span>
                {activeTab === tab.id && <ChevronRight className="w-3.5 h-3.5" />}
              </button>
            ))}
          </div>
        </div>

        {/* Main Settings Content */}
        <div className="flex-1 min-w-0">
          {/* ─── STORE CONFIGURATION ─── */}
          {activeTab === 'store' && (
            <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl p-6 shadow-soft space-y-4">
              <div className="pb-3 border-b border-slate-100 dark:border-slate-800">
                <h3 className="text-sm font-bold text-slate-900 dark:text-white flex items-center gap-2">
                  <Store className="w-4 h-4 text-blue-600" />
                  Store & Business Details
                </h3>
                <p className="text-xs text-slate-400 mt-0.5">These details appear on POS invoices and official store communications</p>
              </div>

              <div className="flex flex-col sm:flex-row sm:items-center gap-3">
                <div className="w-16 h-16 rounded-xl bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 flex items-center justify-center overflow-hidden shrink-0">
                  {storeForm.logoUrl ? (
                    <img
                      src={resolveAssetUrl(storeForm.logoUrl)}
                      alt="Business logo preview"
                      className="w-full h-full object-contain"
                    />
                  ) : (
                    <Store className="w-6 h-6 text-slate-300 dark:text-slate-600" />
                  )}
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <input
                    ref={storeLogoInputRef}
                    type="file"
                    accept={IMAGE_ACCEPT}
                    onChange={handleStoreLogoSelect}
                    className="hidden"
                  />
                  <button
                    type="button"
                    onClick={() => storeLogoInputRef.current?.click()}
                    disabled={isUploadingLogo}
                    className="flex items-center gap-1.5 px-3 py-2 text-xs font-semibold text-blue-600 bg-blue-50 dark:bg-blue-950/50 hover:bg-blue-100 disabled:opacity-60 rounded-xl"
                  >
                    <Upload className="w-3.5 h-3.5" />
                    {isUploadingLogo ? 'Uploading...' : 'Upload Business Logo'}
                  </button>
                  {storeForm.logoUrl && (
                    <button
                      type="button"
                      onClick={() => setStoreForm(prev => ({ ...prev, logoUrl: '' }))}
                      className="px-3 py-2 text-xs text-slate-500 hover:bg-slate-100 dark:hover:bg-slate-800 rounded-xl"
                    >
                      Remove Logo
                    </button>
                  )}
                  <span className="text-[11px] text-slate-400">Used on your business invoices.</span>
                </div>
              </div>

              <div className="grid grid-cols-1 md:grid-cols-2 gap-4 text-xs">
                {[
                  { label: 'Store / Business Name *', key: 'name', placeholder: 'e.g. Stockify Supermart' },
                  { label: 'Store Code / Branch ID', key: 'storeCode', placeholder: 'e.g. STK-BLR-04' },
                  { label: 'GSTIN Registration Number', key: 'gstNumber', placeholder: '29AABCU9603R1ZM' },
                  { label: 'Primary Contact Phone', key: 'phone', placeholder: '+91 80 4123 9900' },
                  { label: 'Official Email Address', key: 'email', placeholder: 'contact@yourstore.com' },
                  { label: 'Default GST Tax Rate (%)', key: 'taxRate', type: 'select', options: [0, 5, 12, 18, 28] }].map(field => (
                    <div key={field.key}>
                      <label className="block font-bold text-slate-700 dark:text-slate-300 mb-1">{field.label}</label>
                      {field.type === 'select' ? (
                        <select
                          value={storeForm[field.key] ?? ''}
                          onChange={(e) => setStoreForm({
                            ...storeForm,
                            [field.key]: e.target.value === '' ? '' : Number(e.target.value)
                          })}
                          className="w-full px-3 py-2 bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 rounded-xl focus:outline-none focus:border-blue-500 text-slate-900 dark:text-white"
                        >
                          <option value="">Not configured</option>
                          {field.options.map(rate => (
                            <option key={rate} value={rate}>{rate}%</option>
                          ))}
                        </select>
                      ) : (
                        <input
                          type={field.type || 'text'}
                          value={storeForm[field.key] || ''}
                          onChange={(e) => setStoreForm({ ...storeForm, [field.key]: e.target.value })}
                          placeholder={field.placeholder}
                          className="w-full px-3 py-2 bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 rounded-xl focus:outline-none focus:border-blue-500 text-slate-900 dark:text-white"
                        />
                      )}
                    </div>
                  ))}

                <div className="md:col-span-2">
                  <label htmlFor="store-timezone" className="block text-xs font-bold text-slate-700 dark:text-slate-300 mb-1">
                    Business Time Zone
                  </label>
                  <TimezoneSelect
                    id="store-timezone"
                    value={storeForm.timezone || ''}
                    onChange={(zone) => {
                      setStoreForm(prev => ({ ...prev, timezone: zone }));
                      setTimezoneError('');
                    }}
                    options={timezoneChoices}
                    disabled={!canEditTimeZone || isSaving}
                    error={timezoneError}
                  />
                  {!canEditTimeZone && (
                    <p className="mt-1 text-[11px] text-slate-400">
                      Only an Admin can change the business time zone.
                    </p>
                  )}
                  <p className="mt-1 text-[11px] text-slate-400">
                    Every team member follows this zone. It controls business-local dates on invoices,
                    analytics, expiry tracking and all time-based reports — it is not your device&apos;s time zone.
                  </p>
                </div>

                <div className="md:col-span-2">
                  <label htmlFor="store-week-start" className="block text-xs font-bold text-slate-700 dark:text-slate-300 mb-1">
                    Week Starts On
                  </label>
                  <select
                    id="store-week-start"
                    value={weekStartValue}
                    onChange={(e) => setStoreForm(prev => ({ ...prev, weekStartsOn: Number(e.target.value) }))}
                    disabled={!canEditWeekStart || isSaving}
                    className="w-full px-3 py-2 bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 rounded-xl focus:outline-none focus:border-blue-500 text-slate-900 dark:text-white text-xs disabled:opacity-60"
                  >
                    {WEEK_START_OPTIONS.map(({ value, label }) => (
                      <option key={value} value={value}>{label}</option>
                    ))}
                  </select>
                  {!canEditWeekStart && (
                    <p className="mt-1 text-[11px] text-slate-400">
                      Only an Admin can change the week start day.
                    </p>
                  )}
                  <p className="mt-1 text-[11px] text-slate-400">
                    Every team member follows this day. It sets the reporting week for the dashboard,
                    sales analytics and Ask AI (e.g. Monday–Sunday), using the business time zone above.
                  </p>
                </div>

                <div className="md:col-span-2">
                  <label className="block text-xs font-bold text-slate-700 dark:text-slate-300 mb-1">Full Business Address</label>
                  <textarea
                    rows={2}
                    value={storeForm.address || ''}
                    onChange={(e) => setStoreForm({ ...storeForm, address: e.target.value })}
                    placeholder="Complete registered business address"
                    className="w-full px-3 py-2 bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 rounded-xl focus:outline-none focus:border-blue-500 text-slate-900 dark:text-white text-xs"
                  />
                </div>

                <div className="md:col-span-2">
                  <label className="block text-xs font-bold text-slate-700 dark:text-slate-300 mb-1">POS Invoice Header Message</label>
                  <input
                    type="text"
                    value={storeForm.receiptHeader || ''}
                    onChange={(e) => setStoreForm({ ...storeForm, receiptHeader: e.target.value })}
                    placeholder="e.g. Thank you for shopping with us!"
                    className="w-full px-3 py-2 bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 rounded-xl focus:outline-none focus:border-blue-500 text-slate-900 dark:text-white text-xs"
                  />
                </div>

                <div className="md:col-span-2">
                  <label className="block text-xs font-bold text-slate-700 dark:text-slate-300 mb-1">POS Invoice Footer / Returns Policy</label>
                  <input
                    type="text"
                    value={storeForm.receiptFooter || ''}
                    onChange={(e) => setStoreForm({ ...storeForm, receiptFooter: e.target.value })}
                    placeholder="e.g. Goods once sold can be exchanged within 7 days."
                    className="w-full px-3 py-2 bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 rounded-xl focus:outline-none focus:border-blue-500 text-slate-900 dark:text-white text-xs"
                  />
                </div>
              </div>

              <div className="flex justify-end pt-2">
                <button
                  onClick={handleSaveStore}
                  disabled={isSaving}
                  className="flex items-center gap-2 px-5 py-2.5 bg-blue-600 hover:bg-blue-700 disabled:opacity-60 text-white text-xs font-bold rounded-xl shadow-md transition-colors"
                >
                  {isSaving ? <RefreshCw className="w-3.5 h-3.5 animate-spin" /> : <Save className="w-3.5 h-3.5" />}
                  Save Store Configuration
                </button>
              </div>
            </div>
          )}

          {/* ─── MY PROFILE ─── */}
          {activeTab === 'profile' && (
            <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl p-6 shadow-soft space-y-4">
              <div className="pb-3 border-b border-slate-100 dark:border-slate-800">
                <h3 className="text-sm font-bold text-slate-900 dark:text-white flex items-center gap-2">
                  <User className="w-4 h-4 text-blue-600" />
                  My Account Profile
                </h3>
                <p className="text-xs text-slate-400 mt-0.5">Your identity used in audit trails, invoices and system access logs</p>
              </div>

              <div className="flex items-center gap-4">
                {profileForm.avatarUrl ? (
                  <img
                    src={resolveAssetUrl(profileForm.avatarUrl)}
                    alt={profileForm.fullName}
                    className="w-20 h-20 rounded-2xl object-contain bg-slate-50 dark:bg-slate-800 ring-2 ring-slate-200 dark:ring-slate-700"
                  />
                ) : (
                  <div className="w-20 h-20 rounded-2xl bg-slate-100 dark:bg-slate-800 text-slate-500 dark:text-slate-300 flex items-center justify-center font-bold text-2xl ring-2 ring-slate-200 dark:ring-slate-700">
                    {(profileForm.fullName || 'U').charAt(0).toUpperCase()}
                  </div>
                )}
                <div>
                  <h4 className="font-bold text-slate-900 dark:text-white">{profileForm.fullName || 'Unnamed user'}</h4>
                  <p className="text-xs text-slate-400">{profileForm.email}</p>
                  <div className="mt-1.5 flex items-center gap-2">
                    <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[10px] font-bold bg-blue-100 dark:bg-blue-950/60 text-blue-700 dark:text-blue-300">
                      <Shield className="w-3 h-3" />
                      {currentRole}
                    </span>
                    {profileForm.department && (
                      <span className="text-[10px] text-slate-400">{profileForm.department}</span>
                    )}
                  </div>
                </div>
              </div>

              <div className="grid grid-cols-1 md:grid-cols-2 gap-4 text-xs pt-2 border-t border-slate-100 dark:border-slate-800">
                <div>
                  <label className="block font-bold text-slate-700 dark:text-slate-300 mb-1">Full Name</label>
                  <input
                    type="text"
                    value={profileForm.fullName || ''}
                    onChange={(e) => setProfileForm({ ...profileForm, fullName: e.target.value })}
                    placeholder="Your full name"
                    className="w-full px-3 py-2 bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 rounded-xl focus:outline-none focus:border-blue-500 text-slate-900 dark:text-white"
                  />
                </div>

                <div>
                  <label className="block font-bold text-slate-700 dark:text-slate-300 mb-1">Email Address</label>
                  <input
                    type="text"
                    value={profileForm.email || ''}
                    readOnly
                    className="w-full px-3 py-2 bg-slate-100 dark:bg-slate-800/60 border border-slate-200 dark:border-slate-700 rounded-xl text-slate-500 dark:text-slate-400 cursor-not-allowed"
                  />
                </div>

                <div>
                  <label className="block font-bold text-slate-700 dark:text-slate-300 mb-1">Phone Number</label>
                  <input
                    type="text"
                    value={profileForm.phone || ''}
                    onChange={(e) => setProfileForm({ ...profileForm, phone: e.target.value })}
                    placeholder="+919876543210"
                    className="w-full px-3 py-2 bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 rounded-xl focus:outline-none focus:border-blue-500 text-slate-900 dark:text-white"
                  />
                </div>

                <div>
                  <label className="block font-bold text-slate-700 dark:text-slate-300 mb-1">Job Designation</label>
                  <input
                    type="text"
                    value={profileForm.jobDesignation || ''}
                    onChange={(e) => setProfileForm({ ...profileForm, jobDesignation: e.target.value })}
                    placeholder="e.g. Store Manager"
                    className="w-full px-3 py-2 bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 rounded-xl focus:outline-none focus:border-blue-500 text-slate-900 dark:text-white"
                  />
                </div>

                <div className="md:col-span-2">
                  <label className="block font-bold text-slate-700 dark:text-slate-300 mb-1">Department</label>
                  <input
                    type="text"
                    value={profileForm.department || ''}
                    onChange={(e) => setProfileForm({ ...profileForm, department: e.target.value })}
                    placeholder="e.g. Operations"
                    className="w-full px-3 py-2 bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 rounded-xl focus:outline-none focus:border-blue-500 text-slate-900 dark:text-white"
                  />
                </div>

                <div className="md:col-span-2">
                  <label className="block font-bold text-slate-700 dark:text-slate-300 mb-1">Profile Picture</label>
                  <div className="flex flex-wrap items-center gap-2">
                    <label className="inline-flex items-center gap-1.5 px-3 py-2 bg-slate-100 dark:bg-slate-800 hover:bg-slate-200 dark:hover:bg-slate-700 border border-slate-200 dark:border-slate-700 rounded-xl cursor-pointer font-bold text-slate-700 dark:text-slate-200 transition-colors">
                      {isUploadingAvatar ? (
                        <RefreshCw className="w-3.5 h-3.5 animate-spin" />
                      ) : (
                        <Upload className="w-3.5 h-3.5" />
                      )}
                      {isUploadingAvatar ? 'Uploading...' : 'Upload Image'}
                      <input
                        type="file"
                        accept={IMAGE_ACCEPT}
                        onChange={handleAvatarUpload}
                        disabled={isUploadingAvatar}
                        className="hidden"
                      />
                    </label>
                    {profileForm.avatarUrl && (
                      <button
                        type="button"
                        onClick={() => setProfileForm({ ...profileForm, avatarUrl: '' })}
                        className="px-3 py-2 text-slate-500 hover:text-rose-600 font-bold"
                      >
                        Remove
                      </button>
                    )}
                    <span className="text-[10px] text-slate-400">JPG, PNG, WEBP or GIF up to 3 MB.</span>
                  </div>
                </div>
              </div>

              {changePasswordRestriction && (
                <div
                  className="p-3 rounded-xl bg-rose-50 dark:bg-rose-950/30 border border-rose-200 dark:border-rose-900 text-xs font-semibold text-rose-700 dark:text-rose-300"
                  role="alert"
                >
                  {changePasswordRestriction}
                </div>
              )}

              {/* Authorization Notice */}


              {/* <div className="p-3 bg-blue-50 dark:bg-blue-950/30 rounded-xl border border-blue-200 dark:border-blue-900 text-xs text-blue-800 dark:text-blue-300">
                <div className="flex items-center gap-2 font-bold mb-1">
                  <Lock className="w-3.5 h-3.5" />
                  Server-enforced permissions
                </div>
                Your current role <strong>{currentRole}</strong> is enforced by the backend (JWT + MongoDB RBAC). Profile changes are saved to your account and applied across all sessions.
              </div> */}

              <div className="flex items-center justify-between gap-3">
                <button
                  type="button"
                  onClick={openChangePassword}
                  className="text-xs font-bold text-rose-600 hover:text-rose-700 dark:text-rose-400 dark:hover:text-rose-300 hover:underline"
                >
                  Change Password
                </button>

                <button
                  onClick={handleSaveProfile}
                  disabled={isSaving}
                  className="flex items-center gap-2 px-5 py-2.5 bg-blue-600 hover:bg-blue-700 disabled:opacity-60 text-white text-xs font-bold rounded-xl shadow-md transition-colors"
                >
                  {isSaving ? <RefreshCw className="w-3.5 h-3.5 animate-spin" /> : <Save className="w-3.5 h-3.5" />}
                  Update Profile
                </button>
              </div>
            </div>
          )}

          {/* ─── TEAM MEMBERS ─── */}
          {activeTab === 'users' && (
            <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl p-6 shadow-soft space-y-4">
              <div className="flex items-center justify-between pb-3 border-b border-slate-100 dark:border-slate-800">
                <div>
                  <h3 className="text-sm font-bold text-slate-900 dark:text-white flex items-center gap-2">
                    <Users className="w-4 h-4 text-blue-600" />
                    Team Members
                  </h3>
                  <p className="text-xs text-slate-400 mt-0.5">Real members of your business, synchronized with User Management</p>
                </div>
                <button
                  onClick={() => navigate('/users')}
                  className="flex items-center gap-1.5 px-3 py-2 text-xs font-bold text-white bg-blue-600 hover:bg-blue-700 rounded-xl shadow-sm transition-colors"
                >
                  <ExternalLink className="w-3.5 h-3.5" />
                  Manage in User Management
                </button>
              </div>

              {/* Role Descriptions */}
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 text-xs">
                {[
                  { role: 'Admin', color: 'bg-blue-50 dark:bg-blue-950/40 text-blue-800 dark:text-blue-300 border-blue-200 dark:border-blue-800', desc: 'Full system access — all modules, settings, data management' },
                  { role: 'Manager', color: 'bg-purple-50 dark:bg-purple-950/40 text-purple-800 dark:text-purple-300 border-purple-200 dark:border-purple-800', desc: 'Inventory, PO, analytics access. No system settings' },
                  { role: 'Staff', color: 'bg-emerald-50 dark:bg-emerald-950/40 text-emerald-800 dark:text-emerald-300 border-emerald-200 dark:border-emerald-800', desc: 'POS register, product lookup and stock viewing only' }
                ].map(r => (
                  <div key={r.role} className={`p-3 rounded-xl border ${r.color}`}>
                    <span className="font-bold block mb-1">{r.role}</span>
                    <span className="text-[10px] opacity-80">{r.desc}</span>
                  </div>
                ))}
              </div>

              {teamLoading ? (
                <div className="py-8 text-center text-xs text-slate-400">Loading team members...</div>
              ) : teamMembers.length === 0 ? (
                <div className="py-8 text-center text-xs text-slate-400">
                  No team members found for this business yet.
                </div>
              ) : (
                <div className="divide-y divide-slate-100 dark:divide-slate-800">
                  {teamMembers.map((member) => (
                    <div key={member.id} className="py-3 flex items-center justify-between gap-3 text-xs">
                      <div className="flex items-center gap-3">
                        <div className="w-9 h-9 rounded-xl bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-300 flex items-center justify-center font-bold text-sm shrink-0">
                          {(member.fullName || 'U').charAt(0).toUpperCase()}
                        </div>
                        <div>
                          <div className="flex items-center gap-2">
                            <span className="font-bold text-slate-900 dark:text-white">{member.fullName}</span>
                            {member.id === user?.id && (
                              <span className="text-[9px] font-bold px-1.5 py-0.5 rounded bg-blue-100 dark:bg-blue-950/60 text-blue-700 dark:text-blue-300">You</span>
                            )}
                          </div>
                          <span className="text-slate-400">{member.email}</span>
                        </div>
                      </div>

                      <div className="flex items-center gap-2 shrink-0">
                        <span className={`px-2 py-0.5 rounded-full text-[10px] font-bold ${member.role === 'Admin' ? 'bg-blue-100 text-blue-700 dark:bg-blue-950/60 dark:text-blue-400'
                          : member.role === 'Manager' ? 'bg-purple-100 text-purple-700 dark:bg-purple-950/60 dark:text-purple-400'
                            : 'bg-emerald-100 text-emerald-700 dark:bg-emerald-950/60 dark:text-emerald-400'
                          }`}>
                          {member.role}
                        </span>
                        <span className={`px-2 py-0.5 text-[10px] font-bold rounded-full ${member.isActive
                          ? 'bg-emerald-100 text-emerald-700 dark:bg-emerald-950/60 dark:text-emerald-400'
                          : 'bg-slate-100 text-slate-500 dark:bg-slate-800'
                          }`}>
                          {member.isActive ? 'Active' : 'Inactive'}
                        </span>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {/* ─── PREFERENCES ─── */}
          {activeTab === 'preferences' && (
            <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl p-6 shadow-soft space-y-5">
              <div className="pb-3 border-b border-slate-100 dark:border-slate-800">
                <h3 className="text-sm font-bold text-slate-900 dark:text-white flex items-center gap-2">
                  <Palette className="w-4 h-4 text-blue-600" />
                  Application Preferences & UI Settings
                </h3>
              </div>

              {/* Theme Toggle */}
              <div className="flex items-center justify-between p-4 bg-slate-50 dark:bg-slate-800/60 rounded-xl border border-slate-200 dark:border-slate-700">
                <div>
                  <h4 className="text-xs font-bold text-slate-900 dark:text-white">Interface Color Mode</h4>
                  <p className="text-[11px] text-slate-400 mt-0.5">Switch between light and dark application theme</p>
                </div>
                <button
                  onClick={toggleTheme}
                  className={`relative w-12 h-6 rounded-full transition-colors ${theme === 'dark' ? 'bg-blue-600' : 'bg-slate-300'
                    }`}
                >
                  <div className={`absolute top-0.5 w-5 h-5 rounded-full bg-white shadow-sm flex items-center justify-center transition-all ${theme === 'dark' ? 'left-6' : 'left-0.5'
                    }`}>
                    {theme === 'dark' ? (
                      <Moon className="w-3 h-3 text-blue-600" />
                    ) : (
                      <Sun className="w-3 h-3 text-amber-500" />
                    )}
                  </div>
                </button>
              </div>

              {/* Preference Toggles */}
              <div className="space-y-3">
                {[
                  { key: 'enableEmailAlerts', label: 'Enable Email Stockout Alerts', desc: 'Receive email notifications when stock falls below threshold' },
                  { key: 'enableSoundEffects', label: 'Enable POS Sound Effects', desc: 'Play audio feedback on successful checkout and error events' },
                  { key: 'autoPrintReceipt', label: 'Auto-Print POS Receipt', desc: 'Automatically trigger receipt print dialog after each sale' },
                  { key: 'compactView', label: 'Compact Table View', desc: 'Reduce row height and padding in data tables for more information density' }
                ].map((pref) => (
                  <div
                    key={pref.key}
                    className="flex items-center justify-between p-3.5 bg-slate-50 dark:bg-slate-800/60 rounded-xl border border-slate-100 dark:border-slate-800"
                  >
                    <div>
                      <h4 className="text-xs font-bold text-slate-900 dark:text-white">{pref.label}</h4>
                      <p className="text-[11px] text-slate-400 mt-0.5">{pref.desc}</p>
                    </div>
                    <button
                      onClick={() => setPrefsForm(prev => ({ ...prev, [pref.key]: !prev[pref.key] }))}
                      className={`relative w-10 h-5 rounded-full transition-colors shrink-0 ml-3 ${prefsForm[pref.key] ? 'bg-blue-600' : 'bg-slate-300 dark:bg-slate-600'
                        }`}
                    >
                      <div className={`absolute top-0.5 w-4 h-4 rounded-full bg-white shadow-sm transition-all ${prefsForm[pref.key] ? 'left-5' : 'left-0.5'
                        }`} />
                    </button>
                  </div>
                ))}
              </div>

              {/* Threshold Settings */}
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4 text-xs pt-2 border-t border-slate-100 dark:border-slate-800">
                <div>
                  <label className="block font-bold text-slate-700 dark:text-slate-300 mb-1">
                    Global Low Stock Alert Threshold (units)
                  </label>
                  <input
                    type="number"
                    min="1"
                    value={prefsForm.lowStockThresholdGlobal}
                    onChange={(e) => setPrefsForm({ ...prefsForm, lowStockThresholdGlobal: Number(e.target.value) })}
                    className="w-full px-3 py-2 bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 rounded-xl focus:outline-none focus:border-blue-500 text-slate-900 dark:text-white"
                  />
                </div>
                <div>
                  <label className="block font-bold text-slate-700 dark:text-slate-300 mb-1">
                    Expiry Advance Warning Period (days)
                  </label>
                  <input
                    type="number"
                    min="1"
                    value={prefsForm.expiryAlertDays}
                    onChange={(e) => setPrefsForm({ ...prefsForm, expiryAlertDays: Number(e.target.value) })}
                    className="w-full px-3 py-2 bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 rounded-xl focus:outline-none focus:border-blue-500 text-slate-900 dark:text-white"
                  />
                </div>
              </div>

              {/* Monthly Revenue Target (Admin only) */}
              {isAdmin && (
                <div className="pt-4 border-t border-slate-100 dark:border-slate-800 space-y-3">
                  <div>
                    <h4 className="text-xs font-bold text-slate-900 dark:text-white">
                      Monthly Revenue Target
                    </h4>
                    <p className="text-[11px] text-slate-400 mt-0.5">
                      Set a revenue target for each month. Dashboard will compare actual sales against this target.
                    </p>
                  </div>

                  <div className="grid grid-cols-1 md:grid-cols-2 gap-4 text-xs">
                    <div>
                      <label className="block font-bold text-slate-700 dark:text-slate-300 mb-1">
                        Select Month
                      </label>
                      <input
                        type="month"
                        value={targetMonth}
                        onChange={(e) => {
                          setTargetMonth(e.target.value);
                          setTargetDraft(null);
                        }}
                        className="w-full px-3 py-2 bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 rounded-xl focus:outline-none focus:border-blue-500 text-slate-900 dark:text-white"
                      />
                    </div>

                    <div>
                      <label className="block font-bold text-slate-700 dark:text-slate-300 mb-1">
                        Revenue Target
                      </label>
                      <input
                        type="number"
                        min="0"
                        step="0.01"
                        placeholder="Enter monthly target amount"
                        value={
                          targetDraft !== null
                            ? targetDraft
                            : monthlyTargets[targetMonth] ?? ''
                        }
                        onChange={(e) => setTargetDraft(e.target.value)}
                        className="w-full px-3 py-2 bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 rounded-xl focus:outline-none focus:border-blue-500 text-slate-900 dark:text-white"
                      />
                    </div>
                  </div>

                  <div className="flex justify-end">
                    <button
                      onClick={handleSaveMonthlyTarget}
                      disabled={isSavingTarget}
                      className="flex items-center gap-2 px-5 py-2.5 bg-emerald-600 hover:bg-emerald-700 disabled:opacity-60 text-white text-xs font-bold rounded-xl shadow-md transition-colors"
                    >
                      {isSavingTarget ? (
                        <RefreshCw className="w-3.5 h-3.5 animate-spin" />
                      ) : (
                        <Save className="w-3.5 h-3.5" />
                      )}
                      Save Monthly Target
                    </button>
                  </div>
                </div>
              )}

              <div className="flex justify-end">
                <button
                  onClick={handleSavePrefs}
                  disabled={isSaving}
                  className="flex items-center gap-2 px-5 py-2.5 bg-blue-600 hover:bg-blue-700 disabled:opacity-60 text-white text-xs font-bold rounded-xl shadow-md transition-colors"
                >
                  {isSaving ? <RefreshCw className="w-3.5 h-3.5 animate-spin" /> : <Save className="w-3.5 h-3.5" />}
                  Save Preferences
                </button>
              </div>
            </div>
          )}

          {/* ─── DATA MANAGEMENT ─── */}
          {activeTab === 'data' && (
            <div className="space-y-4">
              {isAdmin && (
                <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl p-6 shadow-soft">
                  <h3 className="text-sm font-bold text-slate-900 dark:text-white flex items-center gap-2 pb-3 border-b border-slate-100 dark:border-slate-800 mb-4">
                    <Crown className="w-4 h-4 text-amber-500" />
                    Transfer Business Ownership
                  </h3>

                  <p className="text-xs text-slate-500 dark:text-slate-400">
                    Hand over this business to another member or an external person. The recipient
                    must verify their email and accept the transfer before any access is granted.
                    On completion, you become a Manager and all existing data is preserved.
                  </p>

                  <div className="mt-3 p-3 bg-amber-50 dark:bg-amber-950/30 rounded-xl border border-amber-200 dark:border-amber-900 text-[11px] text-amber-800 dark:text-amber-300 flex items-start gap-2">
                    <ShieldCheck className="w-3.5 h-3.5 mt-0.5 shrink-0" />
                    <span>
                      This action requires your password and an email verification code. Only the
                      current business Owner can transfer ownership.
                    </span>
                  </div>

                  <div className="mt-4 flex justify-end">
                    <button
                      onClick={openTransferModal}
                      className="flex items-center gap-2 px-4 py-2.5 text-xs font-bold text-white bg-blue-600 hover:bg-blue-700 rounded-xl shadow-md transition-colors"
                    >
                      <ArrowRightLeft className="w-3.5 h-3.5" />
                      Transfer Ownership
                    </button>
                  </div>
                </div>
              )}

              <div className="bg-white dark:bg-slate-900 border border-rose-200 dark:border-rose-900/50 rounded-2xl p-6 shadow-soft">
                <h3 className="text-sm font-bold text-rose-700 dark:text-rose-400 flex items-center gap-2 pb-3 border-b border-rose-100 dark:border-rose-900/50 mb-4">
                  <AlertTriangle className="w-4 h-4" />
                  Account & Data Lifecycle
                </h3>

                <p className="text-xs text-slate-500 dark:text-slate-400">
                  {isBusinessClosure
                    ? 'Closing your account as the business owner deactivates your business and revokes access for every member immediately. All business data is retained for 7 days so you can recover the business using your registered email. If it is not recovered within 7 days, the business and all of its data are permanently deleted. This action requires email verification.'
                    : 'Leaving removes your membership of this business and revokes your access immediately. Historical invoices, sales and audit records are preserved. This action requires email verification.'}
                </p>

                <div className="mt-4 flex justify-end">
                  <button
                    onClick={openDeleteModal}
                    className="flex items-center gap-2 px-4 py-2.5 text-xs font-bold text-white bg-rose-600 hover:bg-rose-700 rounded-xl shadow-md shadow-rose-500/20 transition-colors"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                    {isBusinessClosure ? 'Close My Business & Delete Account' : 'Leave Business & Delete Account'}
                  </button>
                </div>
              </div>

            </div>
          )}
        </div>
      </div>

      {/* Change Password Modal */}
      <Modal
        isOpen={isChangePasswordOpen}
        onClose={() => {
          if (!isChangingPassword) setIsChangePasswordOpen(false);
        }}
        title="Change Password"
        subtitle="Changing your password signs you out of every device."
        maxWidth="max-w-md"
      >
        <form
          onSubmit={(e) => {
            e.preventDefault();
            handleChangePassword();
          }}
        >
          <div className="space-y-3">
            {changePasswordError && (
              <div
                className="p-3 rounded-xl bg-rose-50 dark:bg-rose-950/30 border border-rose-200 dark:border-rose-900 text-xs font-semibold text-rose-700 dark:text-rose-300"
                role="alert"
              >
                {changePasswordError}
              </div>
            )}

            <div>
              <label className="block text-xs font-bold text-slate-700 dark:text-slate-300 mb-1">
                Current Password
              </label>
              <div className="relative">
                <input
                  type={showCurrentPassword ? 'text' : 'password'}
                  autoComplete="current-password"
                  value={changePasswordForm.currentPassword}
                  onChange={(e) => {
                    setChangePasswordForm({ ...changePasswordForm, currentPassword: e.target.value });
                    setChangePasswordError('');
                  }}
                  onKeyDown={(e) => {
                    // Enter moves to the next field instead of submitting.
                    if (e.key === 'Enter') {
                      e.preventDefault();
                      newPasswordInputRef.current?.focus();
                    }
                  }}
                  placeholder="Enter your current password"
                  className="w-full px-3 py-2 pr-10 bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 rounded-xl focus:outline-none focus:border-blue-500 text-slate-900 dark:text-white"
                />
                <button
                  type="button"
                  onClick={() => setShowCurrentPassword((prev) => !prev)}
                  aria-label={showCurrentPassword ? 'Hide password' : 'Show password'}
                  className="absolute inset-y-0 right-0 flex items-center px-3 text-slate-400 hover:text-slate-600 dark:hover:text-slate-200"
                >
                  {showCurrentPassword ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                </button>
              </div>
            </div>

            <div>
              <label className="block text-xs font-bold text-slate-700 dark:text-slate-300 mb-1">
                New Password
              </label>
              <div className="relative">
                <input
                  ref={newPasswordInputRef}
                  type={showNewPassword ? 'text' : 'password'}
                  autoComplete="new-password"
                  value={changePasswordForm.newPassword}
                  onChange={(e) => {
                    setChangePasswordForm({ ...changePasswordForm, newPassword: e.target.value });
                    setChangePasswordError('');
                  }}
                  onKeyDown={(e) => {
                    // Enter moves to the next field instead of submitting.
                    if (e.key === 'Enter') {
                      e.preventDefault();
                      confirmPasswordInputRef.current?.focus();
                    }
                  }}
                  placeholder="Enter your new password"
                  className="w-full px-3 py-2 pr-10 bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 rounded-xl focus:outline-none focus:border-blue-500 text-slate-900 dark:text-white"
                />
                <button
                  type="button"
                  onClick={() => setShowNewPassword((prev) => !prev)}
                  aria-label={showNewPassword ? 'Hide password' : 'Show password'}
                  className="absolute inset-y-0 right-0 flex items-center px-3 text-slate-400 hover:text-slate-600 dark:hover:text-slate-200"
                >
                  {showNewPassword ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                </button>
              </div>
            </div>

            <div>
              <label className="block text-xs font-bold text-slate-700 dark:text-slate-300 mb-1">
                Confirm New Password
              </label>
              <div className="relative">
                <input
                  ref={confirmPasswordInputRef}
                  type={showConfirmPassword ? 'text' : 'password'}
                  autoComplete="new-password"
                  value={changePasswordForm.confirmPassword}
                  onChange={(e) => {
                    setChangePasswordForm({ ...changePasswordForm, confirmPassword: e.target.value });
                    setChangePasswordError('');
                  }}
                  placeholder="Re-enter your new password"
                  className="w-full px-3 py-2 pr-10 bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 rounded-xl focus:outline-none focus:border-blue-500 text-slate-900 dark:text-white"
                />
                <button
                  type="button"
                  onClick={() => setShowConfirmPassword((prev) => !prev)}
                  aria-label={showConfirmPassword ? 'Hide password' : 'Show password'}
                  className="absolute inset-y-0 right-0 flex items-center px-3 text-slate-400 hover:text-slate-600 dark:hover:text-slate-200"
                >
                  {showConfirmPassword ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                </button>
              </div>
            </div>

            <p className="text-[10px] text-slate-400">
              Use at least 8 characters with an uppercase letter, a lowercase letter, a
              number and a special symbol.
            </p>
          </div>

          <div className="flex justify-end gap-2 mt-5">
            <button
              type="button"
              onClick={() => setIsChangePasswordOpen(false)}
              disabled={isChangingPassword}
              className="px-4 py-2 text-xs font-bold text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800 disabled:opacity-60 rounded-xl transition-colors"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={isChangingPassword}
              className="flex items-center gap-2 px-5 py-2 text-xs font-bold text-white bg-blue-600 hover:bg-blue-700 disabled:opacity-60 rounded-xl shadow-md transition-colors"
            >
              {isChangingPassword ? <RefreshCw className="w-3.5 h-3.5 animate-spin" /> : <Lock className="w-3.5 h-3.5" />}
              Change Password
            </button>
          </div>
        </form>
      </Modal>

      {/* Account Deletion Modal */}
      <Modal
        isOpen={isDeleteOpen}
        onClose={() => setIsDeleteOpen(false)}
        title={isBusinessClosure ? 'Close Business & Delete Account' : 'Leave Business & Delete Account'}
        subtitle="Email verification is required. The verification code is single-use and expires in 15 minutes."
        maxWidth="max-w-lg"
      >
        <div className="space-y-4">
          <div className="p-3 bg-rose-50 dark:bg-rose-950/30 rounded-xl border border-rose-200 dark:border-rose-900 text-xs text-rose-800 dark:text-rose-300">
            <div className="flex items-center gap-2 font-bold mb-1">
              <AlertTriangle className="w-3.5 h-3.5" />
              What will happen
            </div>
            {isBusinessClosure ? (
              <ul className="list-disc pl-4 space-y-0.5">
                <li>Your business is deactivated and hidden from active use immediately.</li>
                <li>Access and active sessions are revoked for every member of this business.</li>
                <li>Pending invitations are revoked.</li>
                <li>All business data is retained for 7 days for recovery.</li>
                <li>If not recovered within 7 days, the business and all its data are permanently deleted.</li>
                <li>You can recover the business within 7 days using your registered email.</li>
              </ul>
            ) : (
              <ul className="list-disc pl-4 space-y-0.5">
                <li>Your membership of this business is removed.</li>
                <li>Your access and active sessions are revoked immediately.</li>
                <li>Historical invoices, sales and audit records are preserved.</li>
              </ul>
            )}
          </div>

          {deleteStep === 'confirm' ? (
            <div className="space-y-2">
              <p className="text-xs text-slate-500 dark:text-slate-400">
                We will send a verification code to <strong>{user?.email}</strong>. Enter it on the next step to confirm.
              </p>
              {isBusinessClosure && (
                <p className="text-[11px] text-amber-700 dark:text-amber-400">
                  After confirming, your business is scheduled for permanent deletion. You will have 7 days to recover it using this same email address.
                </p>
              )}
            </div>
          ) : (
            <div>
              <label className="block text-xs font-bold text-slate-700 dark:text-slate-300 mb-1">
                Verification code
              </label>
              <div className="relative">
                <MailCheck className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
                <input
                  type="text"
                  value={deleteToken}
                  onChange={(e) => {
                    setDeleteToken(e.target.value);
                    setDeleteError('');
                  }}
                  placeholder="Paste the code from your email"
                  className={`w-full pl-9 pr-3 py-2 text-xs bg-slate-50 dark:bg-slate-800 border rounded-xl focus:outline-none ${deleteError
                    ? 'border-rose-500'
                    : 'border-slate-200 dark:border-slate-700 focus:border-blue-500'
                    }`}
                />
              </div>
            </div>
          )}

          {deleteError && (
            <p className="text-[11px] text-rose-500" role="alert">{deleteError}</p>
          )}

          <div className="flex items-center justify-end gap-2 pt-3 border-t border-slate-100 dark:border-slate-800">
            <button
              type="button"
              onClick={() => setIsDeleteOpen(false)}
              className="px-4 py-2 text-xs text-slate-600 hover:bg-slate-100 rounded-xl"
            >
              Cancel
            </button>

            {deleteStep === 'confirm' ? (
              <button
                type="button"
                onClick={handleRequestDeletionCode}
                disabled={isDeleting}
                className="flex items-center gap-2 px-5 py-2 text-xs font-bold text-white bg-rose-600 hover:bg-rose-700 disabled:opacity-60 rounded-xl shadow-md transition-colors"
              >
                {isDeleting ? <RefreshCw className="w-3.5 h-3.5 animate-spin" /> : <MailCheck className="w-3.5 h-3.5" />}
                Send Verification Code
              </button>
            ) : (
              <button
                type="button"
                onClick={handleConfirmDeletion}
                disabled={isDeleting}
                className="flex items-center gap-2 px-5 py-2 text-xs font-bold text-white bg-rose-600 hover:bg-rose-700 disabled:opacity-60 rounded-xl shadow-md transition-colors"
              >
                {isDeleting ? <RefreshCw className="w-3.5 h-3.5 animate-spin" /> : <Trash2 className="w-3.5 h-3.5" />}
                Confirm &amp; Delete
              </button>
            )}
          </div>
        </div>
      </Modal>

      {/* Ownership Transfer Modal (Owner only, verified multi-step) */}
      <Modal
        isOpen={isTransferOpen}
        onClose={() => setIsTransferOpen(false)}
        title="Transfer Business Ownership"
        subtitle="Your password and an email verification code are required. Only you can transfer ownership."
        maxWidth="max-w-lg"
      >
        <div className="space-y-4">
          {transferStep === 'recipient' && (
            <>
              <div className="p-3 bg-amber-50 dark:bg-amber-950/30 rounded-xl border border-amber-200 dark:border-amber-900 text-xs text-amber-800 dark:text-amber-300">
                <div className="flex items-center gap-2 font-bold mb-1">
                  <AlertTriangle className="w-3.5 h-3.5" />
                  What will happen
                </div>
                <ul className="list-disc pl-4 space-y-0.5">
                  <li>The recipient is added to this business with the Owner role.</li>
                  <li>Your role changes to Manager on completion.</li>
                  <li>All products, inventory, sales and invoices are preserved.</li>
                  <li>The recipient gets no access until they accept the transfer.</li>
                </ul>
              </div>

              <div>
                <label className="block text-xs font-bold text-slate-700 dark:text-slate-300 mb-1">
                  Recipient email
                </label>
                <input
                  type="email"
                  value={transferForm.recipientEmail}
                  onChange={(e) => {
                    setTransferForm(prev => ({ ...prev, recipientEmail: e.target.value }));
                    setTransferError('');
                  }}
                  placeholder="new.owner@example.com"
                  className="w-full px-3 py-2 text-xs bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 rounded-xl focus:outline-none focus:border-blue-500"
                />
                <p className="mt-1 text-[11px] text-slate-400">
                  Works for an existing member or someone without a Stockify account yet.
                </p>
              </div>

              <div>
                <label className="block text-xs font-bold text-slate-700 dark:text-slate-300 mb-1">
                  Your current password
                </label>
                <div className="relative">
                  <Lock className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
                  <input
                    type="password"
                    value={transferForm.password}
                    onChange={(e) => {
                      setTransferForm(prev => ({ ...prev, password: e.target.value }));
                      setTransferError('');
                    }}
                    placeholder="Confirm your identity"
                    className={`w-full pl-9 pr-3 py-2 text-xs bg-slate-50 dark:bg-slate-800 border rounded-xl focus:outline-none ${transferError
                      ? 'border-rose-500'
                      : 'border-slate-200 dark:border-slate-700 focus:border-blue-500'
                      }`}
                  />
                </div>
              </div>
            </>
          )}

          {transferStep === 'otp' && (
            <>
              <p className="text-xs text-slate-500 dark:text-slate-400">
                We sent a 6-digit verification code to <strong>{user?.email}</strong>. Enter it below
                to send the acceptance invitation to <strong>{transferRecipient}</strong>.
              </p>
              <div>
                <label className="block text-xs font-bold text-slate-700 dark:text-slate-300 mb-1">
                  Verification code
                </label>
                <div className="relative">
                  <MailCheck className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
                  <input
                    type="text"
                    inputMode="numeric"
                    maxLength={6}
                    value={transferOtp}
                    onChange={(e) => {
                      setTransferOtp(e.target.value.replace(/\D/g, ''));
                      setTransferError('');
                    }}
                    placeholder="6-digit code"
                    className={`w-full pl-9 pr-3 py-2 text-xs bg-slate-50 dark:bg-slate-800 border rounded-xl focus:outline-none tracking-widest ${transferError
                      ? 'border-rose-500'
                      : 'border-slate-200 dark:border-slate-700 focus:border-blue-500'
                      }`}
                  />
                </div>
              </div>
            </>
          )}

          {transferStep === 'done' && (
            <div className="text-center py-2">
              <div className="mx-auto w-12 h-12 rounded-full bg-emerald-100 dark:bg-emerald-950/40 flex items-center justify-center">
                <ShieldCheck className="w-6 h-6 text-emerald-600 dark:text-emerald-400" />
              </div>
              <h4 className="mt-3 text-sm font-bold text-slate-900 dark:text-white">
                Invitation sent
              </h4>
              <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
                We emailed an acceptance link to <strong>{transferRecipient}</strong>. Ownership
                changes only after they verify and accept. The link expires in 72 hours.
              </p>
            </div>
          )}

          {transferError && (
            <p className="text-[11px] text-rose-500" role="alert">{transferError}</p>
          )}

          <div className="flex items-center justify-end gap-2 pt-3 border-t border-slate-100 dark:border-slate-800">
            {transferStep === 'done' ? (
              <button
                type="button"
                onClick={() => setIsTransferOpen(false)}
                className="px-5 py-2 text-xs font-bold text-white bg-blue-600 hover:bg-blue-700 rounded-xl shadow-md transition-colors"
              >
                Done
              </button>
            ) : (
              <>
                <button
                  type="button"
                  onClick={() => setIsTransferOpen(false)}
                  className="px-4 py-2 text-xs text-slate-600 hover:bg-slate-100 rounded-xl"
                >
                  Cancel
                </button>
                {transferStep === 'recipient' ? (
                  <button
                    type="button"
                    onClick={handleInitiateTransfer}
                    disabled={isTransferring}
                    className="flex items-center gap-2 px-5 py-2 text-xs font-bold text-white bg-blue-600 hover:bg-blue-700 disabled:opacity-60 rounded-xl shadow-md transition-colors"
                  >
                    {isTransferring ? <RefreshCw className="w-3.5 h-3.5 animate-spin" /> : <ArrowRightLeft className="w-3.5 h-3.5" />}
                    Send Verification Code
                  </button>
                ) : (
                  <button
                    type="button"
                    onClick={handleVerifyTransfer}
                    disabled={isTransferring}
                    className="flex items-center gap-2 px-5 py-2 text-xs font-bold text-white bg-blue-600 hover:bg-blue-700 disabled:opacity-60 rounded-xl shadow-md transition-colors"
                  >
                    {isTransferring ? <RefreshCw className="w-3.5 h-3.5 animate-spin" /> : <ShieldCheck className="w-3.5 h-3.5" />}
                    Verify &amp; Send Invitation
                  </button>
                )}
              </>
            )}
          </div>
        </div>
      </Modal>

      {/* Profile Picture Cropper */}
      <ImageCropModal
        file={avatarCropFile}
        isOpen={!!avatarCropFile}
        onCancel={() => setAvatarCropFile(null)}
        onCropComplete={handleCroppedAvatarUpload}
        aspectRatio={1}
        cropShape="circle"
        title="Crop Profile Picture"
      />
    </div>
  );
};
