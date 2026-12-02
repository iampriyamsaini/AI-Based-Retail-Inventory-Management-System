import React, { useEffect, useState } from 'react';
import { resolveAssetUrl } from '../../utils/media';

/**
 * Renders a user's uploaded profile picture with a graceful fallback to the
 * first letter of their name.
 *
 * - Reuses the existing profile-image storage via `resolveAssetUrl`.
 * - Missing, empty, invalid or unreachable image URLs fall back to the
 *   first-letter avatar so the layout never breaks.
 * - Reflects profile-picture changes immediately because it renders the
 *   live `user` object from AuthContext.
 */
export const UserAvatar = ({ user, className = '' }) => {
  const avatarUrl = resolveAssetUrl(user?.avatarUrl);
  const initial = (user?.fullName || 'U').charAt(0).toUpperCase();

  const [failed, setFailed] = useState(false);

  // Re-attempt loading whenever the stored URL changes.
  useEffect(() => {
    setFailed(false);
  }, [avatarUrl]);

  if (!avatarUrl || failed) {
    return <div className={className}>{initial}</div>;
  }

  return (
    <img
      src={avatarUrl}
      alt={user?.fullName || 'User'}
      onError={() => setFailed(true)}
      className={`${className} object-cover`}
    />
  );
};
