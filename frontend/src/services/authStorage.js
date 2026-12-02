
const TOKEN_KEY = 'stockify_access_token';
const REFRESH_KEY = 'stockify_refresh_token';
const PROFILE_KEY = 'stockify_profile';
const NOTICE_KEY = 'stockify_auth_notice';
const SUCCESS_KEY = 'stockify_auth_success';

// The access token, rotating refresh token and last-known profile all live in
// sessionStorage. sessionStorage survives a page refresh (F5) within the same
// tab, which is what keeps a browser refresh from destroying a valid session.
export const authStorage = {
  getToken: () => sessionStorage.getItem(TOKEN_KEY),

  setToken: (token) => {
    sessionStorage.setItem(TOKEN_KEY, token);
  },

  clearToken: () => {
    sessionStorage.removeItem(TOKEN_KEY);
  },

  getRefreshToken: () => sessionStorage.getItem(REFRESH_KEY),

  setRefreshToken: (token) => {
    if (token) {
      sessionStorage.setItem(REFRESH_KEY, token);
    }
  },

  clearRefreshToken: () => {
    sessionStorage.removeItem(REFRESH_KEY);
  },

  // Cached profile so a transient (non-auth) failure while restoring the
  // session does not force the user back to the login screen.
  getProfile: () => {
    try {
      const value = sessionStorage.getItem(PROFILE_KEY);
      return value ? JSON.parse(value) : null;
    } catch (error) {
      return null;
    }
  },

  setProfile: (profile) => {
    try {
      if (profile) {
        sessionStorage.setItem(PROFILE_KEY, JSON.stringify(profile));
      }
    } catch (error) {
      // Ignore storage quota / serialisation issues.
    }
  },

  clearProfile: () => {
    sessionStorage.removeItem(PROFILE_KEY);
  },

  // One-shot message shown on the login screen after a session ends.
  setNotice: (message) => {
    if (message) {
      sessionStorage.setItem(NOTICE_KEY, message);
    }
  },

  takeNotice: () => {
    const value = sessionStorage.getItem(NOTICE_KEY);
    sessionStorage.removeItem(NOTICE_KEY);
    return value;
  },

  // One-shot SUCCESS banner shown on the login screen. It lives in
  // sessionStorage (not react-router state) so it reliably survives clearing
  // the session and the redirect from a protected page — the situation where
  // a redirect-guard can otherwise overwrite the router state.
  setSuccessNotice: (message) => {
    if (message) {
      sessionStorage.setItem(SUCCESS_KEY, message);
    }
  },

  getSuccessNotice: () => sessionStorage.getItem(SUCCESS_KEY),

  clearSuccessNotice: () => {
    sessionStorage.removeItem(SUCCESS_KEY);
  },

  clearAll: () => {
    sessionStorage.removeItem(TOKEN_KEY);
    sessionStorage.removeItem(REFRESH_KEY);
    sessionStorage.removeItem(PROFILE_KEY);
  }
};
